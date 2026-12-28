"""The Smart Irrigation Integration."""

import contextlib
import logging
import math
from datetime import datetime as _datetime
from datetime import timedelta

import homeassistant.util.dt as dt_util
from homeassistant.components.sensor import DOMAIN as PLATFORM
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import (
    CONF_ELEVATION,
    CONF_LATITUDE,
    CONF_LONGITUDE,
    EVENT_HOMEASSISTANT_STOP,
    STATE_UNAVAILABLE,
    STATE_UNKNOWN,
)
from homeassistant.core import (
    Event,
    HomeAssistant,
    State,
    SupportsResponse,
    asyncio,
    callback,
)
from homeassistant.helpers import (
    config_validation as cv,
)
from homeassistant.helpers import (
    device_registry as dr,
)
from homeassistant.helpers import (
    entity_registry as er,
)
from homeassistant.helpers import (
    issue_registry as ir,
)
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.dispatcher import (
    async_dispatcher_connect,
    async_dispatcher_send,
)
from homeassistant.helpers.event import (
    async_call_later,
    async_track_state_change_event,
    async_track_time_change,
    async_track_time_interval,
)
from homeassistant.helpers.start import async_at_started
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator
from homeassistant.util import slugify
from homeassistant.util.unit_system import METRIC_SYSTEM

from . import const, illuminance
from .alerts import ZoneUnwateredMixin
from .blueprint_install import async_install_bundled_blueprints
from .calc_log import CalculationLogger
from .calc_problem import (
    FORECAST_WITHOUT_SERVICE,
    NO_READINGS,
    NO_SENSOR_GROUP,
    CalculationProblemMixin,
)
from .calculation import CalculationMixin
from .card import async_register_card
from .delivery import daily_calculation_on
from .deprecated_actions import deprecated
from .engine_binding import EngineBindingMixin
from .entity import device_by_identifier
from .exceptions import SmartIrrigationError
from .flow_calibration import FlowCalibrationMixin
from .helpers import (
    altitudeToPressure,
    check_time,
    convert_between,
    convert_mapping_to_metric,
    fired_today,
    loadModules,
    mapping_sources_changed,
    relative_to_absolute_pressure,
)
from .hourly_et import solar_elevation_sin
from .leak_watch import LeakWatchMixin
from .live_estimate import LiveEstimateMixin
from .liveness import WeatherLivenessMixin, last_report
from .llm_api import async_sync_llm_api
from .master_switch import irrigation_off, opens_valves
from .observed_watering import ObservedWateringMixin
from .one_choice import (
    ISSUE_MOVED,
    first_program,
    migration_changes,
    moved_the_valves,
)
from .panel import async_register_panel, remove_panel
from .program_adjust import ADJUST_PROGRAM_SCHEMA
from .program_migration import conversion_changes
from .program_notify import async_setup_program_notify
from .program_scheduler import ProgramSchedulerMixin
from .programs import LastProgramError, check_program_chains, normalize_programs
from .scheduler import RecurringScheduleManager, SeasonalAdjustmentManager
from .service_handlers import ServiceHandlersMixin
from .set_aside import SetAsideMixin
from .skip_conditions import SkipConditionsMixin, thresholds_for_storage
from .store import DATA_REGISTRY, SmartIrrigationStorage, async_get_registry
from .supplies import normalize_supplies
from .triggers import TriggersMixin
from .valve_runner import ValveRunnerMixin
from .watering_calendar import WateringCalendarMixin
from .watering_control import (
    NEXT_STEP_SCHEMA,
    PAUSE_WATERING_SCHEMA,
    RUN_PROGRAM_SCHEMA,
    SET_PROGRAM_ENABLED_SCHEMA,
    SET_SCHEDULE_ENABLED_SCHEMA,
    SET_SCHEDULE_SCHEMA,
    SET_STEP_ENABLED_SCHEMA,
    STOP_PROGRAM_SCHEMA,
    SUSPEND_SCHEMA,
    WATER_ZONE_SCHEMA,
)
from .weathermodules.HAWeatherEntityClient import HAWeatherEntityClient
from .weathermodules.OpenMeteoClient import OpenMeteoClient
from .weathermodules.OWMClient import OWMClient
from .weathermodules.PirateWeatherClient import PirateWeatherClient
from .weathermodules.SolarRadiationFallback import SolarRadiationFallbackClient
from .websockets import async_register_websockets

_LOGGER = logging.getLogger(__name__)

# "_datetime", not "datetime": the datetime platform is the submodule
# smart_irrigation.datetime, and importing it rebinds the package's own
# "datetime" name to that module.


def _normalize_api_key(value):
    """Trim a configured API key while preserving keyless services."""
    return value.strip() if isinstance(value, str) else None


CONFIG_SCHEMA = cv.config_entry_only_config_schema(const.DOMAIN)


async def async_setup(hass: HomeAssistant, config):
    """Track states and offer events for sensors."""
    return True


async def _migrate_duration_unique_ids(hass: HomeAssistant, entry, store) -> None:
    """Migrate the zone duration sensor's legacy unique_id.

    The duration sensor historically used its own entity_id as unique_id
    (``sensor.smart_irrigation_<slug>`` -- the only entity that did). Rewrite it
    to ``smart_irrigation_<zone_id>_duration`` to match the per-zone scheme. The
    registry entry (hence the entity_id and recorded history) carries over.

    Idempotent: already-migrated ids do not start with ``sensor.`` so they are
    skipped. The ``sensor.`` prefix uniquely identifies the legacy duration ids.

    The per-zone device + unique_id migration approach is adapted from JustChr's
    Smart Irrigation fork (https://github.com/JustChr/HAsmartirrigation), MIT.
    """
    legacy_prefix = f"{PLATFORM}.{const.DOMAIN}_"  # "sensor.smart_irrigation_"
    try:
        zone_ids = list(getattr(store, "zones", None) or [])
    except TypeError:  # store not fully initialized (e.g. mocked) -> nothing to migrate
        return
    slug_to_zone_id = {}
    for zone_id in zone_ids:
        zone = store.get_zone(zone_id)
        name = zone.get(const.ZONE_NAME) if zone else None
        if name:
            slug_to_zone_id.setdefault(slugify(name), zone.get(const.ZONE_ID, zone_id))

    registry = er.async_get(hass)
    entries = er.async_entries_for_config_entry(registry, entry.entry_id)
    # Every unique_id currently in use for this entry, so we never rewrite a
    # legacy id onto one that is already taken (which would hard-fail setup).
    taken = {e.unique_id for e in entries}

    for reg_entry in entries:
        uid = reg_entry.unique_id
        if (
            reg_entry.domain != PLATFORM
            or not isinstance(uid, str)
            or not uid.startswith(legacy_prefix)
        ):
            continue
        zone_id = slug_to_zone_id.get(uid[len(legacy_prefix) :])
        if zone_id is None:
            continue
        target = f"{const.DOMAIN}_{zone_id}_duration"
        if target == uid:
            continue
        if target in taken:
            # The target id already exists -- a stale duplicate left by a
            # downgrade/upgrade cycle. Remove this legacy duplicate instead of
            # colliding, so the integration always sets up.
            _LOGGER.warning(
                "Smart Irrigation: removing duplicate legacy duration entity "
                "%s (unique_id %s); %s already exists",
                reg_entry.entity_id,
                uid,
                target,
            )
            registry.async_remove(reg_entry.entity_id)
            taken.discard(uid)
            continue
        registry.async_update_entity(reg_entry.entity_id, new_unique_id=target)
        taken.discard(uid)
        taken.add(target)


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry):
    """Set up Smart Irrigation from a config entry."""

    _LOGGER.info("async_setup_entry called for %s", entry.entry_id)

    session = async_get_clientsession(hass)

    store = await async_get_registry(hass)
    # Lay down the example blueprints so they are one click away in the UI:
    # each once, unless the general setting says not to (#930). It can never
    # fail hard, so it is safe this early.
    await async_install_bundled_blueprints(hass, store)
    # store Weather Service info in hass.data
    hass.data.setdefault(const.DOMAIN, {})
    # load store info into hass.data[const.DOMAIN]
    config = await store.async_get_config()
    hass.data[const.DOMAIN][const.CONF_USE_WEATHER_SERVICE] = config.get(
        const.CONF_USE_WEATHER_SERVICE, const.CONF_DEFAULT_USE_WEATHER_SERVICE
    )
    hass.data[const.DOMAIN][const.CONF_WEATHER_SERVICE] = config.get(
        const.CONF_WEATHER_SERVICE, const.CONF_DEFAULT_WEATHER_SERVICE
    )

    # check the entry to see if it matches up, if not, set it.
    if const.CONF_USE_WEATHER_SERVICE in entry.data:
        hass.data[const.DOMAIN][const.CONF_USE_WEATHER_SERVICE] = entry.data.get(
            const.CONF_USE_WEATHER_SERVICE
        )
        if hass.data[const.DOMAIN][const.CONF_USE_WEATHER_SERVICE]:
            if const.CONF_WEATHER_SERVICE in entry.data:
                hass.data[const.DOMAIN][const.CONF_WEATHER_SERVICE] = entry.data.get(
                    const.CONF_WEATHER_SERVICE
                )
            if const.CONF_WEATHER_SERVICE_API_KEY in entry.data:
                hass.data[const.DOMAIN][const.CONF_WEATHER_SERVICE_API_KEY] = (
                    _normalize_api_key(
                        entry.data.get(const.CONF_WEATHER_SERVICE_API_KEY)
                    )
                )
            hass.data[const.DOMAIN][const.CONF_WEATHER_SERVICE_ENTITY] = entry.data.get(
                const.CONF_WEATHER_SERVICE_ENTITY
            )
            hass.data[const.DOMAIN][const.CONF_WEATHER_SERVICE_API_VERSION] = (
                entry.data.get(const.CONF_WEATHER_SERVICE_API_VERSION)
            )
    # check for OWM config and migrate accordingly
    if entry.data.get("use_owm"):
        if "owm_api_key" in entry.data:
            hass.data[const.DOMAIN][const.CONF_WEATHER_SERVICE_API_KEY] = entry.data[
                "owm_api_key"
            ]
    # Options (set by the Reconfigure flow) override the data set at install.
    # Apply them whenever present, not only when use_weather_service itself
    # changed: reconfiguring just the API key must take effect, otherwise the
    # stale key in entry.data keeps being used and the service returns 401 (#683).
    if const.CONF_USE_WEATHER_SERVICE in entry.options:
        hass.data[const.DOMAIN][const.CONF_USE_WEATHER_SERVICE] = entry.options.get(
            const.CONF_USE_WEATHER_SERVICE
        )
        if const.CONF_WEATHER_SERVICE in entry.options:
            hass.data[const.DOMAIN][const.CONF_WEATHER_SERVICE] = entry.options.get(
                const.CONF_WEATHER_SERVICE
            )
        if const.CONF_WEATHER_SERVICE_API_KEY in entry.options:
            hass.data[const.DOMAIN][const.CONF_WEATHER_SERVICE_API_KEY] = (
                _normalize_api_key(
                    entry.options.get(const.CONF_WEATHER_SERVICE_API_KEY)
                )
            )
        if const.CONF_WEATHER_SERVICE_ENTITY in entry.options:
            hass.data[const.DOMAIN][const.CONF_WEATHER_SERVICE_ENTITY] = (
                entry.options.get(const.CONF_WEATHER_SERVICE_ENTITY)
            )
        if const.CONF_WEATHER_SERVICE_API_VERSION in entry.options:
            hass.data[const.DOMAIN][const.CONF_WEATHER_SERVICE_API_VERSION] = (
                entry.options.get(const.CONF_WEATHER_SERVICE_API_VERSION)
            )

    # Removed because of addition of other weather services than OWM
    # check if API version is 2.5, force it to be 3.0. API keys should still be valid.
    # if const.CONF_WEATHER_SERVICE_API_VERSION in hass.data[const.DOMAIN]:
    #    if hass.data[const.DOMAIN][const.CONF_WEATHER_SERVICE_API_VERSION] == "2.5":
    #        hass.data[const.DOMAIN][const.CONF_WEATHER_SERVICE_API_VERSION] = "3.0"
    coordinator = SmartIrrigationCoordinator(hass, session, entry, store)

    device_registry = dr.async_get(hass)
    device_registry.async_get_or_create(
        config_entry_id=entry.entry_id,
        identifiers={(const.DOMAIN, coordinator.id)},
        name=const.NAME,
        model=const.NAME,
        sw_version=const.VERSION,
        manufacturer=const.MANUFACTURER,
    )

    hass.data[const.DOMAIN]["coordinator"] = coordinator
    hass.data[const.DOMAIN]["zones"] = {}

    # Zones added on the zones page before #907 was fixed have no engine and
    # were never calculated; they get the one their card showed.
    await coordinator.async_bind_engineless_zones()

    # Set up unit system change listener
    async def handle_core_config_change(event):
        """Handle Home Assistant core configuration changes, specifically unit system changes."""
        _LOGGER.debug("Core_config_updated fired: %s", event.data)
        if (
            const.DOMAIN not in hass.data
            or "coordinator" not in hass.data[const.DOMAIN]
        ):
            return

        # Check if unit system has changed by comparing current vs coordinator's cached unit system
        coordinator = hass.data[const.DOMAIN]["coordinator"]
        current_unit_system = hass.config.units

        # Store the previous unit system in coordinator if not already stored
        if not hasattr(coordinator, "_previous_unit_system"):
            coordinator.previous_unit_system = current_unit_system
            return

        # Check if unit system actually changed
        if coordinator.previous_unit_system != current_unit_system:
            _LOGGER.info(
                "Home Assistant unit system changed from %s to %s, updating Smart Irrigation",
                coordinator.previous_unit_system.name,
                current_unit_system.name,
            )

            # Update coordinator's cached unit system
            coordinator.previous_unit_system = current_unit_system

            # Trigger unit system update
            await coordinator.async_handle_unit_system_change()
        else:
            _LOGGER.debug("Core config updated but unit system unchanged")

    coordinator.previous_unit_system = hass.config.units
    # hass.bus.async_listen(
    #    "core_config_updated", core_config_updated_listener_factory(hass)
    # )
    # async_listen returns the unsubscribe callback; hand it to the entry so the
    # listener dies with it. Dropping it left one live listener per reload, each
    # holding a stale coordinator (#805).
    entry.async_on_unload(
        hass.bus.async_listen("core_config_updated", handle_core_config_change)
    )
    _LOGGER.info(
        "Registered listener for Home Assistant core config changes (unit system)"
    )

    # make sure we capture the use_owm state
    await store.async_update_config(
        {const.CONF_USE_WEATHER_SERVICE: coordinator.use_weather_service}
    )

    # NOTE: ne PAS passer data={} ici — ça écrasait entièrement entry.data, qui
    # est le SEUL endroit où la clé API du service météo est persistée (le store
    # ne la garde pas). Comme le config flow ne pose jamais d'unique_id,
    # entry.unique_id reste None et ce bloc s'exécute à CHAQUE setup : l'ancien
    # data={} effaçait donc la clé à chaque redémarrage (elle ne survivait qu'en
    # mémoire jusque-là). Bug partagé avec l'upstream Smart Irrigation.
    if entry.unique_id is None:
        hass.config_entries.async_update_entry(entry, unique_id=coordinator.id)

    # One-time migration: rewrite the duration sensor's legacy unique_id (its
    # entity_id) to the per-zone scheme so it joins the per-zone device while
    # keeping its entity_id and recorded history. Idempotent on later setups.
    await _migrate_duration_unique_ids(hass, entry, store)

    # Moved once to the one choice of 2026.11, before anything is armed: it
    # keeps watering as it did (one_choice.py). Before the platforms are set
    # up, since setting them up arms the start: after it, the first start after
    # the update armed the 10.10 start trigger and could start its run, and the
    # programs' schedules were only armed at the next calculation.
    try:
        changes = migration_changes(coordinator.store.config)
        if changes:
            await coordinator.store.async_update_config(changes)
            if len(changes) > 1:
                _LOGGER.info(
                    "Moved to the single setting of what Smart Irrigation does: %s",
                    ", ".join(sorted(k for k in changes if k != "one_choice_migrated")),
                )
            if moved_the_valves(changes):
                # Said once, on the Repairs page: the watering goes on as it
                # did, now from the Watering tab.
                ir.async_create_issue(
                    hass,
                    const.DOMAIN,
                    ISSUE_MOVED,
                    is_fixable=True,
                    is_persistent=True,
                    severity=ir.IssueSeverity.WARNING,
                    translation_key=ISSUE_MOVED,
                )
    except Exception as err:  # noqa: BLE001 - never hold the setup up
        _LOGGER.warning("Could not move to the single setting yet: %s", err)

    # The main program converted once into an ordinary program with steps that
    # water as its cycle did, and "Program on" into the program's schedules
    # (program_migration.py), after the move above, which may give the main
    # program its schedule. deprecated: remove in 2027.11
    try:
        changes = conversion_changes(
            coordinator.store.config,
            await coordinator.store.async_get_zones(),
            hass.config.language,
        )
        if changes:
            await coordinator.store.async_update_config(changes)
            if const.CONF_PROGRAMS in changes:
                _LOGGER.info(
                    "Programs converted: the main program is an ordinary program "
                    "with steps now, and no program has a switch of its own"
                )
    except Exception as err:  # noqa: BLE001 - never hold the setup up
        _LOGGER.warning("Could not convert the main program yet: %s", err)

    _LOGGER.info("Calling async_forward_entry_setups")
    await hass.config_entries.async_forward_entry_setups(
        entry,
        [PLATFORM, "number", "button", "binary_sensor", "switch", "datetime", "valve"],
    )
    _LOGGER.info("Finished calling async_forward_entry_setups")

    # Every entity platform is now subscribed to "_register_entity"; replay the
    # existing zones to all of them at once. Fired here (not from a single
    # platform) so a second platform cannot miss the replay due to setup order.
    async_dispatcher_send(hass, const.DOMAIN + "_platform_loaded")
    # update listener for options flow
    entry.async_on_unload(entry.add_update_listener(options_update_listener))

    # Register the panel (frontend)
    await async_register_panel(hass)
    # The card is a convenience, never a reason for setup to fail.
    await async_register_card(hass)

    # Websocket support
    await async_register_websockets(hass)

    # Register custom services
    register_services(hass)

    # Finish up by setting factory defaults if needed for zones, mappings and modules
    await store.set_up_factory_defaults()

    # Initialize enhanced scheduling managers
    await coordinator.recurring_schedule_manager.async_load_schedules()
    await coordinator.seasonal_adjustment_manager.async_load_adjustments()

    await coordinator.update_subscriptions()

    # Closed-loop bucket: start watching linked valves if the feature is enabled.
    await coordinator.async_setup_observed_watering()

    # Tell the user when a weather sensor stops reporting.
    await coordinator.async_setup_weather_liveness()

    # Full controller: tell the user when a dry zone no program will water.
    await coordinator.async_setup_zone_unwatered_watch()

    # A zone that could not be calculated before the restart still says so.
    await coordinator.async_restore_calculation_issues()

    # Home Assistant stopping does not unload the entry: the runs were only
    # cancelled at the very end, when a service call may no longer go through,
    # and a pump's off-after-delay timer went with them. A pump could run with
    # its valves shut until the next start. The runs are taken down here
    # instead, as a reload does, while the valves and the pumps can still be
    # switched; the next start resumes them as it does after a reload.
    async def _async_close_on_stop(_event) -> None:
        try:
            await coordinator.async_wait_valve_runs(
                coordinator.async_teardown_valve_runs()
            )
        except Exception as e:  # noqa: BLE001 - never hold up the stop
            _LOGGER.warning("Could not close the runs on stop: %s", e)

    entry.async_on_unload(
        hass.bus.async_listen_once(EVENT_HOMEASSISTANT_STOP, _async_close_on_stop)
    )

    # Full controller: the pause and the waiting manual runs a restart interrupted
    # come back first, so the runs resumed below find the pause.
    await coordinator.async_restore_pause_and_queue()
    # Direct valve control: resume any run that was in flight before a restart.
    await coordinator.async_resume_valve_runs()
    # Full controller: once everything is up, a valve left open that no run owns
    # is closed. Later than the resume, because entities load at their own pace.
    async_at_started(hass, coordinator.async_align_valves)
    # Offered to assistants: Home Assistant's MCP server or a conversation
    # agent uses it once the user ticks Smart Irrigation there (llm_api.py).
    async_sync_llm_api(hass, True)
    # Full controller: the programs that name someone to tell (program_notify.py).
    entry.async_on_unload(async_setup_program_notify(hass, coordinator).stop)
    # A zone whose valve keeps failing, set aside when asked (set_aside.py).
    coordinator.async_setup_set_aside()
    entry.async_on_unload(coordinator.async_teardown_set_aside)
    # The meters between the runs (leak_watch.py), set up with the observer.
    entry.async_on_unload(coordinator.async_teardown_leak_watch)
    return True


async def options_update_listener(hass: HomeAssistant, config_entry):
    """Handle options update."""
    # The panel's weather-service editor applies changes in-place and only
    # writes them to the entry for persistence; skip the (heavy, panel-
    # disrupting) reload in that case.
    if hass.data.get(const.DOMAIN, {}).pop("_suppress_options_reload", False):
        _LOGGER.debug(
            "Skipping entry reload: weather service change applied in-place by panel"
        )
        return
    # copy the api key and version to the hass data
    if const.DOMAIN in hass.data:
        hass.data[const.DOMAIN][const.CONF_USE_WEATHER_SERVICE] = (
            config_entry.options.get(const.CONF_USE_WEATHER_SERVICE)
        )
        if hass.data[const.DOMAIN][const.CONF_USE_WEATHER_SERVICE]:
            if const.CONF_WEATHER_SERVICE in config_entry.options:
                hass.data[const.DOMAIN][const.CONF_WEATHER_SERVICE] = (
                    config_entry.options.get(const.CONF_WEATHER_SERVICE)
                )
            if const.CONF_WEATHER_SERVICE_API_KEY in config_entry.options:
                hass.data[const.DOMAIN][const.CONF_WEATHER_SERVICE_API_KEY] = (
                    _normalize_api_key(
                        config_entry.options.get(const.CONF_WEATHER_SERVICE_API_KEY)
                    )
                )
            if const.CONF_WEATHER_SERVICE_ENTITY in config_entry.options:
                hass.data[const.DOMAIN][const.CONF_WEATHER_SERVICE_ENTITY] = (
                    config_entry.options.get(const.CONF_WEATHER_SERVICE_ENTITY)
                )
            hass.data[const.DOMAIN][const.CONF_WEATHER_SERVICE_API_VERSION] = (
                config_entry.options.get(const.CONF_WEATHER_SERVICE_API_VERSION)
            )
        else:
            hass.data[const.DOMAIN][const.CONF_WEATHER_SERVICE] = None
            hass.data[const.DOMAIN][const.CONF_WEATHER_SERVICE_API_KEY] = None
            hass.data[const.DOMAIN][const.CONF_WEATHER_SERVICE_API_VERSION] = None
            hass.data[const.DOMAIN][const.CONF_WEATHER_SERVICE_ENTITY] = None
        await hass.config_entries.async_reload(config_entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry):
    """Unload Smart Irrigation config entry."""
    unload_ok = all(
        await asyncio.gather(
            hass.config_entries.async_forward_entry_unload(entry, PLATFORM),
            hass.config_entries.async_forward_entry_unload(entry, "number"),
            hass.config_entries.async_forward_entry_unload(entry, "button"),
            hass.config_entries.async_forward_entry_unload(entry, "binary_sensor"),
            hass.config_entries.async_forward_entry_unload(entry, "switch"),
            hass.config_entries.async_forward_entry_unload(entry, "datetime"),
            hass.config_entries.async_forward_entry_unload(entry, "valve"),
        )
    )
    if not unload_ok:
        return False

    remove_panel(hass)
    async_sync_llm_api(hass, False)
    coordinator = hass.data[const.DOMAIN]["coordinator"]
    await coordinator.async_unload()
    return True


async def async_remove_entry(hass: HomeAssistant, entry):
    """Remove Smart Irrigation config entry, and its data with it."""
    remove_panel(hass)
    # The store is loaded once and kept in hass.data under a key of its own,
    # which outlived the entry: deleting the file left the zones, the groups
    # and the settings in memory, and adding the integration again took them
    # up and wrote them back. The store goes as well now, loaded or not.
    store = await async_get_registry(hass)
    await store.async_delete()
    hass.data.pop(DATA_REGISTRY, None)
    hass.data.pop(const.DOMAIN, None)


def wind_at_two_metres(speed, height_m):
    """A wind speed measured at ``height_m`` brought to 2 m (FAO-56 Eq. 47).

    Unchanged when the height is not given or cannot be read, which is what a
    sensor group set up before this setting existed gets.
    """
    try:
        height = float(height_m)
    except (TypeError, ValueError):
        return speed
    if height <= 0.5 or height == 2.0:
        return speed
    return speed * 4.87 / math.log(67.8 * height - 5.42)


class SmartIrrigationCoordinator(
    EngineBindingMixin,
    LeakWatchMixin,
    ObservedWateringMixin,
    FlowCalibrationMixin,
    LiveEstimateMixin,
    WeatherLivenessMixin,
    ZoneUnwateredMixin,
    CalculationProblemMixin,
    ValveRunnerMixin,
    ProgramSchedulerMixin,
    SkipConditionsMixin,
    ServiceHandlersMixin,
    SetAsideMixin,
    TriggersMixin,
    WateringCalendarMixin,
    CalculationMixin,
    DataUpdateCoordinator,
):
    """Define an object to hold Smart Irrigation device."""

    def __init__(
        self, hass: HomeAssistant, session, entry, store: SmartIrrigationStorage
    ) -> None:
        """Initialize."""
        self.id = entry.unique_id
        self.hass = hass
        self.entry = entry
        self.store = store
        self.previous_unit_system = hass.config.units
        self.use_weather_service = hass.data[const.DOMAIN][
            const.CONF_USE_WEATHER_SERVICE
        ]

        self.weather_service = hass.data[const.DOMAIN].get(
            const.CONF_WEATHER_SERVICE, None
        )
        self._WeatherServiceClient = None
        if self.use_weather_service:
            # Get effective coordinates before creating weather service clients
            effective_lat, effective_lon, effective_elev = (
                self._get_effective_coordinates()
            )

            api_key = hass.data[const.DOMAIN].get(const.CONF_WEATHER_SERVICE_API_KEY)
            # Open-Meteo is keyless, so build it before the api_key guard.
            if self.weather_service == const.CONF_WEATHER_SERVICE_OM:
                self._WeatherServiceClient = OpenMeteoClient(
                    latitude=effective_lat,
                    longitude=effective_lon,
                    elevation=effective_elev,
                )
            # So is a weather entity: it needs the entity instead.
            elif self.weather_service == const.CONF_WEATHER_SERVICE_HA:
                self._WeatherServiceClient = self._weather_entity_client(
                    hass.data[const.DOMAIN].get(const.CONF_WEATHER_SERVICE_ENTITY),
                    effective_elev,
                )
            elif not api_key:
                _LOGGER.warning(
                    "Weather service '%s' is enabled but no API key is set; "
                    "skipping weather client setup",
                    self.weather_service,
                )
            elif self.weather_service == const.CONF_WEATHER_SERVICE_OWM:
                self._WeatherServiceClient = OWMClient(
                    api_key=api_key,
                    api_version=hass.data[const.DOMAIN].get(
                        const.CONF_WEATHER_SERVICE_API_VERSION
                    ),
                    latitude=effective_lat,
                    longitude=effective_lon,
                    elevation=effective_elev,
                )
            elif self.weather_service == const.CONF_WEATHER_SERVICE_PW:
                self._WeatherServiceClient = PirateWeatherClient(
                    api_key=api_key,
                    api_version="1",
                    latitude=effective_lat,
                    longitude=effective_lon,
                    elevation=effective_elev,
                )

            # OWM and Pirate Weather do not provide solar radiation; transparently
            # fill it (and FAO-56 ET0) from Open-Meteo so those fields can be
            # sourced from the weather service on any provider.
            if self._WeatherServiceClient is not None and self.weather_service in (
                const.CONF_WEATHER_SERVICE_OWM,
                const.CONF_WEATHER_SERVICE_PW,
                const.CONF_WEATHER_SERVICE_HA,
            ):
                self._WeatherServiceClient = SolarRadiationFallbackClient(
                    self._WeatherServiceClient,
                    latitude=effective_lat,
                    longitude=effective_lon,
                    elevation=effective_elev,
                )

        # Initialize coordinates for weather services and other features
        (
            self._effective_latitude,
            self._effective_longitude,
            self._effective_elevation,
        ) = self._get_effective_coordinates()

        # Keep latitude and elevation properties for backward compatibility
        self._latitude = self._effective_latitude
        self._elevation = self._effective_elevation

        # Calculation audit log (#12): opt-in JSONL record of every calculation.
        # ``_mapping_audits`` holds the aggregation audit of each sensor group
        # until the zone calculation that consumes it, ``_pending_calc_record``
        # the record being assembled for the zone currently being calculated.
        self.calc_logger = CalculationLogger(hass)
        self._mapping_audits = {}
        self._pending_calc_record = None

        self._subscriptions = []

        self._subscriptions.append(
            async_dispatcher_connect(
                hass,
                const.DOMAIN + "_platform_loaded",
                self.setup_SmartIrrigation_entities,
            )
        )
        self._track_auto_calc_time_unsub = None
        self._track_auto_update_time_unsub = None
        self._track_auto_update_delay_unsub = None
        # The update schedule the timer was last set up for (#955).
        self._auto_update_schedule = None
        self._track_auto_clear_time_unsub = None
        self._track_sunrise_event_unsub = None
        self._track_irrigation_triggers_unsub = []  # List to track multiple triggers
        self._track_midnight_time_unsub = None
        # Whether a start trigger is actually scheduled right now. False leaves
        # the panel free to say so instead of printing a time nothing will act
        # on (#841).
        self.start_trigger_armed = False
        self._debounced_update_cancel = {}  # mapping_id -> cancel callback
        # set up auto calc time and auto update time from data
        the_config = self.store.get_config()
        the_config[const.CONF_USE_WEATHER_SERVICE] = self.use_weather_service
        the_config[const.CONF_WEATHER_SERVICE] = self.weather_service
        self._start_event_fired_today = fired_today(
            the_config[const.START_EVENT_FIRED_TODAY],
            the_config.get(const.START_EVENT_FIRED_ON),
            dt_util.now().date(),
        )
        if (
            the_config[const.START_EVENT_FIRED_TODAY]
            and not self._start_event_fired_today
        ):
            # Set on a day that ended while Home Assistant was not running, so
            # the midnight reset never came: today is still to be decided.
            _LOGGER.info(
                "Start event flag is from %s, not today: today is still undecided",
                the_config.get(const.START_EVENT_FIRED_ON),
            )
            cleared = {
                const.START_EVENT_FIRED_TODAY: False,
                const.START_EVENT_FIRED_ON: None,
            }
            the_config.update(cleared)
            hass.async_create_task(self.store.async_update_config(dict(cleared)))

        # Fire-and-forget: the timers are set up in the background, from this
        # copy of the configuration. They only set timers up and store nothing:
        # the copy is older than what the setup stores meanwhile, and written
        # back whole it undid it. With "clear weather data" on (the 10.10
        # default) the first start after the update to 2026.11 lost the move to
        # the one choice that way: the 10.10 start trigger was armed, and the
        # move was made again at every start.
        if the_config[const.CONF_AUTO_UPDATE_ENABLED]:
            hass.loop.create_task(self.set_up_auto_update_time(the_config, save=False))
        if daily_calculation_on(the_config):
            hass.loop.create_task(self.set_up_auto_calc_time(the_config, save=False))
        if the_config[const.CONF_AUTO_CLEAR_ENABLED]:
            hass.loop.create_task(self.set_up_auto_clear_time(the_config, save=False))

        # Names of triggers that have already fired today, so each trigger fires
        # independently (replaces the old single global "fired today" block).
        # In-memory; cleared at midnight.
        self._fired_triggers_today: set = set()
        # Today's decision on the conditions about the day (rain forecast,
        # days between irrigation), made at the first start and kept for the
        # day: None = undecided, True = they let it water, False = one vetoes.
        # The conditions of the moment (frost, wind, rain sensor, postponement)
        # are judged at each start instead (triggers._prepare_watering_for_today).
        self._watering_decision_today = True if self._start_event_fired_today else None
        # The checks behind it, {check id: check}, or None until it is made.
        self._day_checks: dict | None = None
        # The structured result of the most recent real watering decision, so
        # the panel can say why a run was skipped rather than only that it was.
        # None until one has been made, and after a restart.
        self._last_skip_evaluation = None

        # Initialize enhanced scheduling managers
        self.recurring_schedule_manager = RecurringScheduleManager(hass, self)
        self.seasonal_adjustment_manager = SeasonalAdjustmentManager(hass, self)

        # WIP v2024.6.X:
        # experiment with subscriptions on sensors
        self._sensor_subscriptions = []
        self._sensors_to_subscribe_to = []

        # Observed watering (closed-loop bucket): subscription to linked valve
        # state changes, the currently-tracked entity set, and per-zone "valve
        # opened at" timestamps. Wired up by async_setup_observed_watering.
        self._observed_unsub = None
        self._observed_entities = frozenset()
        self._observed_on_since = {}
        self._observed_flow_start = {}
        self._observed_zone_by_entity = {}

        # Direct valve control state: per-zone "SI is driving this valve until"
        # markers (suppress the observer), in-flight runs (reboot resume), and
        # the background run tasks (cancelled on unload).
        self._si_driven_until = {}
        self._active_valve_runs = {}
        # Zones a direct run holds from its first moment to its last, soaks
        # included (see valve_runner._run_one_valve). In memory only.
        self._claimed_zones = set()
        self._direct_run_finished = {}
        self._sequential_cycle = None
        # Parallel cycles of the main program under way (valve_runner).
        self._parallel_cycles = 0
        self._valve_run_tasks = set()

        # set up sunrise tracking
        _LOGGER.debug("calling register start event from init")
        # Fire-and-forget: register start event tracking in background
        asyncio.create_task(self.register_start_event())

        # set up midnight tracking
        self._track_midnight_time_unsub = async_track_time_change(
            hass, self._reset_event_fired_today, 0, 0, 0
        )

        # Pass the config entry explicitly: recent HA raises if the coordinator
        # relies on the ContextVar to discover it.
        super().__init__(hass, _LOGGER, name=const.DOMAIN, config_entry=entry)

    def _get_effective_coordinates(self):
        """Get the effective coordinates to use for weather services and calculations.

        Returns manual coordinates if enabled, otherwise falls back to Home Assistant config.

        Returns:
            tuple: (latitude, longitude, elevation)

        """
        # Manual coordinates are saved via the websocket API into the store
        # config (not entry.data / HA config), so read them from there.
        cfg = self.store.config
        manual_enabled = getattr(cfg, const.CONF_MANUAL_COORDINATES_ENABLED, False)

        if manual_enabled:
            # Use manual coordinates
            latitude = getattr(cfg, const.CONF_MANUAL_LATITUDE, None)
            longitude = getattr(cfg, const.CONF_MANUAL_LONGITUDE, None)
            elevation = getattr(cfg, const.CONF_MANUAL_ELEVATION, 0)

            if latitude is not None and longitude is not None:
                _LOGGER.info(
                    "Using manual coordinates: lat=%.6f, lon=%.6f, elevation=%sm",
                    latitude,
                    longitude,
                    elevation,
                )
                return latitude, longitude, elevation
            _LOGGER.warning(
                "Manual coordinates enabled but latitude or longitude not set, falling back to Home Assistant config"
            )

        # Fall back to Home Assistant configuration
        ha_lat = self.hass.config.as_dict().get(CONF_LATITUDE, 45.0)
        ha_lon = self.hass.config.as_dict().get(CONF_LONGITUDE, 0.0)
        ha_elev = self.hass.config.as_dict().get(CONF_ELEVATION, 0)

        _LOGGER.info(
            "Using Home Assistant coordinates: lat=%.6f, lon=%.6f, elevation=%sm",
            ha_lat,
            ha_lon,
            ha_elev,
        )

        # Log warnings for default coordinates
        if ha_lat == 45.0 and self.hass.config.as_dict().get(CONF_LATITUDE) is None:
            _LOGGER.warning(
                "Latitude not configured in Home Assistant, using default latitude of 45.0"
            )
        if ha_elev == 0 and self.hass.config.as_dict().get(CONF_ELEVATION) is None:
            _LOGGER.warning(
                "Elevation not configured in Home Assistant, using default elevation of 0m"
            )

        return ha_lat, ha_lon, ha_elev

    async def setup_SmartIrrigation_entities(self):  # noqa: D102
        zones = await self.store.async_get_zones()

        for zone in zones:
            # self.async_create_zone(zone)
            async_dispatcher_send(self.hass, const.DOMAIN + "_register_entity", zone)

    async def async_handle_unit_system_change(self):
        """Handle changes to the Home Assistant unit system."""
        _LOGGER.info("Processing unit system change for Smart Irrigation")

        # Update sensor entities to refresh their unit display
        async_dispatcher_send(self.hass, const.DOMAIN + "_unit_system_changed")

        # Update frontend/websocket clients
        async_dispatcher_send(self.hass, const.DOMAIN + "_update_frontend")

        _LOGGER.info("Unit system change processing complete")

    async def _full_controller_changes(self, data: dict) -> dict:
        """What switching the full controller on carries with it.

        It drives the valves itself, so direct valve control goes on, and it
        needs a program when there is none, made from the settings that run the
        watering today (one_choice.first_program). Switching it off puts direct valve control back as it was before
        (the programs stay stored for the day it is switched on again), and what
        ran before runs again.
        """
        config = self.store.config
        was_on = getattr(config, const.CONF_FULL_CONTROLLER, False) is True
        if data.get(const.CONF_FULL_CONTROLLER) is not True:
            stays_on = const.CONF_FULL_CONTROLLER not in data and was_on
            if stays_on and data.get(const.CONF_DIRECT_VALVE_CONTROL_ENABLED) is False:
                # The full controller drives the valves: switching that off on
                # its own would leave programs running with no valves to open.
                data = dict(data)
                data[const.CONF_DIRECT_VALVE_CONTROL_ENABLED] = True
            elif data.get(const.CONF_FULL_CONTROLLER) is False and was_on:
                before = getattr(
                    config, const.CONF_DIRECT_VALVE_BEFORE_FULL_CONTROLLER, None
                )
                if before is True or before is False:
                    data = dict(data)
                    # A value sent along with the switch is the user's own.
                    data.setdefault(const.CONF_DIRECT_VALVE_CONTROL_ENABLED, before)
                    data[const.CONF_DIRECT_VALVE_BEFORE_FULL_CONTROLLER] = None
            return data
        data = dict(data)
        if not was_on:
            # Remembered once, when the controller goes on, to be put back.
            current = getattr(config, const.CONF_DIRECT_VALVE_CONTROL_ENABLED, False)
            data[const.CONF_DIRECT_VALVE_BEFORE_FULL_CONTROLLER] = current is True
        data[const.CONF_DIRECT_VALVE_CONTROL_ENABLED] = True
        stored = getattr(self.store.config, const.CONF_PROGRAMS, None)
        programs = data.get(const.CONF_PROGRAMS, stored)
        if not programs:
            # Nothing would water: a first program with the zones that have a
            # valve, started at the moment the start trigger had.
            data[const.CONF_PROGRAMS] = first_program(
                config,
                await self.store.async_get_zones(),
                programs,
                getattr(self.hass.config, "language", None),
            )
        return data

    def _programs_changes(self, data: dict) -> dict:
        """The programs as they are stored, with the marks of the ones that went.

        A program saved is cleaned, and its new schedules get ids that no
        schedule of it has had. The marks kept apart from the programs (when each
        schedule ran last, what is suspended) are dropped for the programs and
        schedules that are not there any more, so that the list does not grow and
        a new schedule cannot inherit the run of an old one.
        """
        config = self.store.config
        last_runs = getattr(config, const.CONF_PROGRAM_LAST_RUNS, None)
        last_runs = last_runs if isinstance(last_runs, dict) else {}
        old_programs = getattr(config, const.CONF_PROGRAMS, None)
        reserved: dict = {}
        for program in old_programs if isinstance(old_programs, list) else []:
            if isinstance(program, dict):
                reserved.setdefault(program.get(const.PROGRAM_ID), set()).update(
                    s.get(const.SCHEDULE_ID)
                    for s in program.get(const.PROGRAM_SCHEDULES) or []
                    if isinstance(s, dict)
                )
        for key in last_runs:
            program_id, _, schedule_id = str(key).partition(":")
            reserved.setdefault(program_id, set()).add(schedule_id)
        programs = normalize_programs(data[const.CONF_PROGRAMS], reserved)
        if not programs and any(isinstance(p, dict) for p in old_programs or []):
            # The last program stays (programs.LastProgramError).
            raise LastProgramError
        # A loop of programs starting each other, or a program deleted while
        # another starts after it (programs.ProgramChainError).
        check_program_chains(programs, old_programs)
        data = {**data, const.CONF_PROGRAMS: programs}
        alive = {
            f"{p.get(const.PROGRAM_ID)}:{s.get(const.SCHEDULE_ID)}"
            for p in programs
            for s in p.get(const.PROGRAM_SCHEDULES) or []
        }
        if const.CONF_PROGRAM_LAST_RUNS not in data:
            kept = {k: v for k, v in last_runs.items() if k in alive}
            if kept != last_runs:
                data[const.CONF_PROGRAM_LAST_RUNS] = kept
        last_started = getattr(config, const.CONF_PROGRAM_LAST_STARTED, None)
        if isinstance(last_started, dict) and (
            const.CONF_PROGRAM_LAST_STARTED not in data
        ):
            program_ids = {p.get(const.PROGRAM_ID) for p in programs}
            kept = {k: v for k, v in last_started.items() if k in program_ids}
            if kept != last_started:
                data[const.CONF_PROGRAM_LAST_STARTED] = kept
        adjustments = getattr(config, const.CONF_PROGRAM_ADJUSTMENTS, None)
        if isinstance(adjustments, dict) and (
            const.CONF_PROGRAM_ADJUSTMENTS not in data
        ):
            program_ids = {p.get(const.PROGRAM_ID) for p in programs}
            kept = {k: v for k, v in adjustments.items() if k in program_ids}
            if kept != adjustments:
                data[const.CONF_PROGRAM_ADJUSTMENTS] = kept
        suspensions = getattr(config, const.CONF_SUSPENSIONS, None)
        if isinstance(suspensions, dict) and const.CONF_SUSPENSIONS not in data:
            program_ids = {p.get(const.PROGRAM_ID) for p in programs}
            kept = {
                k: v
                for k, v in suspensions.items()
                if not k.startswith(f"{const.SUSPEND_PROGRAM}:")
                or k.partition(":")[2] in program_ids
            }
            if kept != suspensions:
                data[const.CONF_SUSPENSIONS] = kept
        return data

    async def async_update_config(self, data):  # noqa: D102
        _LOGGER.debug("[async_update_config]: config changed: %s", data)

        # The freeze and wind thresholds arrive in the unit shown to the user
        # and are stored in C and km/h.
        data = thresholds_for_storage(data, self.hass.config.units is METRIC_SYSTEM)

        # Handle precipitation threshold unit conversion
        # Always store internally in mm, but convert from user units if needed
        if const.CONF_PRECIPITATION_THRESHOLD_MM in data:
            threshold_value = data[const.CONF_PRECIPITATION_THRESHOLD_MM]
            if threshold_value is not None:
                # Check if HA is in metric or imperial mode
                ha_config_is_metric = self.hass.config.units is METRIC_SYSTEM
                if not ha_config_is_metric:
                    # User is in imperial mode, so convert from inches to mm for internal storage
                    threshold_mm = convert_between(
                        const.UNIT_INCH, const.UNIT_MM, threshold_value
                    )
                    data[const.CONF_PRECIPITATION_THRESHOLD_MM] = threshold_mm
                    _LOGGER.debug(
                        "Converted precipitation threshold from %.2f inches to %.2f mm for internal storage",
                        threshold_value,
                        threshold_mm,
                    )
                else:
                    # User is in metric mode, value is already in mm
                    _LOGGER.debug(
                        "Precipitation threshold %.2f mm stored directly (metric mode)",
                        threshold_value,
                    )

        data = await self._full_controller_changes(data)
        if const.CONF_PROGRAMS in data:
            data = self._programs_changes(data)
        if const.CONF_SUPPLIES in data:
            data = {
                **data,
                const.CONF_SUPPLIES: normalize_supplies(data[const.CONF_SUPPLIES]),
            }

        # What was set before this change, read before anything stores it: the
        # schedulers below already write the changes to the store.
        was_full = getattr(self.store.config, const.CONF_FULL_CONTROLLER, False) is True
        was_off = irrigation_off(self.store)
        was_watering = opens_valves(self.store)
        # Who starts the main program's cycle (its own schedules, or the start
        # trigger) before and after this change.
        was_scheduled = self.schedules_start_watering()
        # handle auto calc changes
        await self.set_up_auto_calc_time(data)
        # handle auto update changes, includings updating OWMClient cache settings
        await self.set_up_auto_update_time(data)
        # handle auto clear changes
        await self.set_up_auto_clear_time(data)
        if was_off and data.get(const.CONF_IRRIGATION_ENABLED) is True:
            # Switched on again: what the weather did while it was off is not
            # counted, or the first calculation would take weeks at once.
            await self._start_windows_now()
        await self.store.async_update_config(data)
        start_source_changed = self.schedules_start_watering() != was_scheduled
        if was_full and data.get(const.CONF_FULL_CONTROLLER) is False:
            # Switched off: the extra valves of the zones not running are
            # closed once, the alignment having nothing to do while it is off.
            self._extra_valves_to_align = True
            self._spawn_valve_run(self.async_align_valves())
        # Re-evaluate the observed-watering subscription (the feature toggle may
        # have just changed).
        await self.async_setup_observed_watering()
        # Editing a trigger in the panel only wrote it to the store: the tracker
        # registered at setup kept the old schedule, so the change took effect
        # at the next restart (or the next zone edit / calculation, which do
        # re-register). Re-register when the trigger configuration changed (#800).
        if const.CONF_PROGRAMS in data or const.CONF_FULL_CONTROLLER in data:
            # A program, or its schedules, was edited, or the mode was switched.
            await self.register_program_schedules()
            if start_source_changed:
                # The start trigger is armed again, or let go of, to match.
                await self.register_start_event()
        if (
            const.CONF_FULL_CONTROLLER in data
            and (data.get(const.CONF_FULL_CONTROLLER) is True) != was_full
        ):
            # The mode was switched: start or stop the dry-zone watch.
            await self.async_setup_zone_unwatered_watch()
        elif const.CONF_PROGRAMS in data and was_full:
            # Programs changed: a zone may be covered again, look right away.
            await self.async_check_zone_unwatered()
        if (
            const.CONF_IRRIGATION_START_TRIGGERS in data
            or const.CONF_ACTIVE_START_TRIGGER in data
        ):
            _LOGGER.debug("calling register start event from async_update_config")
            await self.register_start_event()
        if was_watering and not opens_valves(self.store):
            # Switched off, or to calculating only: whatever is watering or
            # waiting stops now. "Calculate only" is not "watering off": it
            # still fires the start event. Asking that alone let the zone that
            # was watering when "Calculate only" was chosen go on with its
            # passes, its valve opened again after the soak.
            _LOGGER.info("Smart Irrigation no longer waters: everything watering stops")
            await self.async_stop_watering()
        async_dispatcher_send(self.hass, const.DOMAIN + "_config_updated")

    async def _start_windows_now(self) -> None:
        """Start every zone's next window now, as a bucket set by hand does."""
        now = _datetime.now()
        for zone in await self.store.async_get_zones():
            zone_id = zone.get(const.ZONE_ID)
            if zone_id is None:
                continue
            await self.store.async_update_zone(
                zone_id,
                {
                    const.ZONE_LAST_CONSUMED_AT: now,
                    const.ZONE_PRECIPITATION_SUPERSEDED: 0.0,
                },
            )

    def _warn_rain_from_a_service_without_it(self, mapping) -> None:
        """Say once, per group, that its rain is taken from a service that has none.

        A weather entity reports no rain that fell, only a forecast of it. A
        group whose rain stays on the weather service then records no rain at
        all, and its zones are watered after every shower.
        """
        if (
            getattr(self, "weather_service", None)
            not in const.CONF_WEATHER_SERVICES_WITHOUT_RAIN
        ):
            return
        warned = getattr(self, "_warned_rain_without_service", None)
        if warned is None:
            warned = self._warned_rain_without_service = set()
        sources = mapping.get(const.MAPPING_MAPPINGS) or {}
        for key in (const.MAPPING_PRECIPITATION, const.MAPPING_CURRENT_PRECIPITATION):
            the_map = sources.get(key)
            if (
                isinstance(the_map, dict)
                and the_map.get(const.MAPPING_CONF_SOURCE)
                == const.MAPPING_CONF_SOURCE_WEATHER_SERVICE
                and mapping.get(const.MAPPING_ID) not in warned
            ):
                warned.add(mapping.get(const.MAPPING_ID))
                _LOGGER.warning(
                    "Sensor group %s takes its rain from the weather service, but "
                    "a weather entity reports no rain that fell: no rain is "
                    "recorded. Choose a rain sensor for it",
                    mapping.get(const.MAPPING_NAME) or mapping.get(const.MAPPING_ID),
                )
                return

    def _weather_entity_client(self, entity_id, elevation):
        """The client for a weather entity as the service, or None without one."""
        if not entity_id:
            _LOGGER.warning(
                "The weather service is a weather entity, but none is chosen; "
                "skipping weather client setup"
            )
            return None
        return HAWeatherEntityClient(
            hass=self.hass, entity_id=entity_id, elevation=elevation
        )

    async def async_apply_weather_service(self, use, service, api_key, entity=None):
        """Apply a weather-service change at runtime (no entry reload).

        Rebuilds the weather client and updates hass.data + store so the change
        takes effect immediately. Persistence across restarts is handled by the
        caller writing the values to the config entry data. ``entity`` is the
        weather entity, for that service.
        """
        self.use_weather_service = bool(use)
        self.weather_service = service if use else None
        self.hass.data[const.DOMAIN][
            const.CONF_USE_WEATHER_SERVICE
        ] = self.use_weather_service
        self.hass.data[const.DOMAIN][const.CONF_WEATHER_SERVICE] = self.weather_service
        self.hass.data[const.DOMAIN][const.CONF_WEATHER_SERVICE_API_KEY] = (
            api_key if use else None
        )
        self.hass.data[const.DOMAIN][const.CONF_WEATHER_SERVICE_ENTITY] = (
            entity if use else None
        )

        self._WeatherServiceClient = None
        if self.use_weather_service:
            lat, lon, elev = self._get_effective_coordinates()
            if self.weather_service == const.CONF_WEATHER_SERVICE_OM:
                # Open-Meteo is keyless.
                self._WeatherServiceClient = OpenMeteoClient(
                    latitude=lat,
                    longitude=lon,
                    elevation=elev,
                )
            elif self.weather_service == const.CONF_WEATHER_SERVICE_HA:
                self._WeatherServiceClient = self._weather_entity_client(entity, elev)
            elif self.weather_service == const.CONF_WEATHER_SERVICE_OWM:
                self._WeatherServiceClient = OWMClient(
                    api_key=api_key,
                    api_version=self.hass.data[const.DOMAIN].get(
                        const.CONF_WEATHER_SERVICE_API_VERSION
                    ),
                    latitude=lat,
                    longitude=lon,
                    elevation=elev,
                )
            elif self.weather_service == const.CONF_WEATHER_SERVICE_PW:
                self._WeatherServiceClient = PirateWeatherClient(
                    api_key=api_key,
                    api_version="1",
                    latitude=lat,
                    longitude=lon,
                    elevation=elev,
                )

            # Fill solar radiation / ET0 from Open-Meteo for services that lack it.
            if self._WeatherServiceClient is not None and self.weather_service in (
                const.CONF_WEATHER_SERVICE_OWM,
                const.CONF_WEATHER_SERVICE_PW,
                const.CONF_WEATHER_SERVICE_HA,
            ):
                self._WeatherServiceClient = SolarRadiationFallbackClient(
                    self._WeatherServiceClient,
                    latitude=lat,
                    longitude=lon,
                    elevation=elev,
                )

        # keep the store in sync so the choice is reflected in the config panel
        await self.store.async_update_config(
            {
                const.CONF_USE_WEATHER_SERVICE: self.use_weather_service,
                const.CONF_WEATHER_SERVICE: self.weather_service,
            }
        )
        async_dispatcher_send(self.hass, const.DOMAIN + "_config_updated")
        _LOGGER.info(
            "Applied weather service in-place: use=%s service=%s",
            self.use_weather_service,
            self.weather_service,
        )

    def _warn_if_update_interval_undersamples_rain(self, data):
        """Warn when the update schedule cannot see all the rain.

        OpenWeatherMap reports precipitation as the amount over the last hour and
        Pirate Weather as an instantaneous rate. Collecting that once every few
        hours leaves the hours in between unobserved, so rain that fell in them
        is missed and rain that fell in a sampled hour is stretched over the
        whole gap. Hourly or more frequent collection is what the water balance
        expects.

        Open-Meteo is exempt: its rain is read from the hourly history at
        calculation time, which covers every hour whatever the schedule (#835).
        """
        if not self.use_weather_service or not data.get(const.CONF_AUTO_UPDATE_ENABLED):
            return
        if getattr(self, "weather_service", None) == const.CONF_WEATHER_SERVICE_OM:
            return
        schedule = data.get(const.CONF_AUTO_UPDATE_SCHEDULE)
        try:
            interval = int(data.get(const.CONF_AUTO_UPDATE_INTERVAL, 1))
        except (TypeError, ValueError):
            return
        too_slow = (schedule == const.CONF_AUTO_UPDATE_HOURLY and interval > 1) or (
            schedule == const.CONF_AUTO_UPDATE_DAILY
        )
        if too_slow:
            _LOGGER.warning(
                "Weather data is collected every %s %s. Precipitation is reported by the "
                "weather service for the last hour only, so rain falling between two "
                "collections is not counted. Set the automatic update interval to 1 hour "
                "(or shorter) for the water balance to see all of it",
                interval,
                schedule,
            )

    async def set_up_auto_update_time(self, data, save=True):  # noqa: D102
        # WIP v2024.6.X:
        # experiment to use subscriptions to catch all updates instead of just on a time schedule
        # Read from the whole configuration: with only the changed field,
        # update_subscriptions saw continuous updates as unset and dropped every
        # sensor subscription, and the enabled flag below raised (#844).
        settings = self._settings(data)
        await self.update_subscriptions(settings)
        self._warn_if_update_interval_undersamples_rain(settings)
        if settings.get(const.CONF_AUTO_UPDATE_ENABLED):
            # CONF_AUTO_UPDATE_SCHEDULE: minute, hour, day
            # CONF_AUTO_UPDATE_INTERVAL: X
            # CONF_AUTO_UPDATE_TIME: first update time
            # 2023.9.0-beta14 experiment: ignore auto update time. Instead do a delay?

            # if check_time(data[const.CONF_AUTO_UPDATE_TIME]):
            # first auto update time is valid
            # update only the actual changed value: auto update time
            #    timesplit = data[const.CONF_AUTO_UPDATE_TIME].split(":")
            #    if self._track_auto_update_time_unsub:
            #        self._track_auto_update_time_unsub()
            #    self._track_auto_update_time_unsub = async_track_time_change(
            #        self.hass,
            #        self._async_track_update_time,
            #        hour=timesplit[0],
            #        minute=timesplit[1],
            #        second=0
            #    )
            #    _LOGGER.info("Scheduled auto update first time update for {}".format(data[const.CONF_AUTO_UPDATE_TIME]))
            # else:
            #    _LOGGER.warning("Schedule auto update time is not valid: {}".format(data[const.CONF_AUTO_UPDATE_TIME]))
            #    raise ValueError("Time is not a valid time")
            # call update track time after waiting [update_delay] seconds

            # Only a change to the update schedule itself sets it up again.
            # Every save of the configuration came through here, a program
            # edited in the panel included, and each one took a reading of
            # every group at once and restarted the interval: 25 identical
            # readings in three minutes while somebody edited (#955).
            schedule = tuple(
                str(settings.get(key))
                for key in (
                    const.CONF_AUTO_UPDATE_SCHEDULE,
                    const.CONF_AUTO_UPDATE_INTERVAL,
                    const.CONF_AUTO_UPDATE_DELAY,
                )
            )
            if schedule == getattr(self, "_auto_update_schedule", None) and (
                self._track_auto_update_time_unsub
                or self._track_auto_update_delay_unsub
            ):
                return
            self._auto_update_schedule = schedule
            delay = 0
            if const.CONF_AUTO_UPDATE_DELAY in data:
                if int(data[const.CONF_AUTO_UPDATE_DELAY]) > 0:
                    delay = int(data[const.CONF_AUTO_UPDATE_DELAY])
                    _LOGGER.info("Delaying auto update with %s seconds", delay)
            # Keep the cancel callback: without it a pending delay survived an
            # unload/reload and started an interval tracker on the dead
            # coordinator (#805). Rescheduling also replaces the previous one.
            if self._track_auto_update_delay_unsub:
                self._track_auto_update_delay_unsub()
            self._track_auto_update_delay_unsub = async_call_later(
                self.hass, timedelta(seconds=delay), self.track_update_time
            )
        elif self._track_auto_update_time_unsub or self._track_auto_update_delay_unsub:
            self._auto_update_schedule = None
            if self._track_auto_update_time_unsub:
                self._track_auto_update_time_unsub()
                self._track_auto_update_time_unsub = None
            # A first update still waiting for its delay would start the
            # interval anyway.
            if self._track_auto_update_delay_unsub:
                self._track_auto_update_delay_unsub()
                self._track_auto_update_delay_unsub = None
            # The client cached each reading for the interval: with no interval
            # left, an update asked for by hand got a reading up to that old.
            if self._WeatherServiceClient:
                self._WeatherServiceClient.cache_seconds = 0
            if save:
                await self.store.async_update_config(data)

    async def update_subscriptions(self, config=None):
        """Update sensor subscriptions for Smart Irrigation coordinator."""
        # WIP v2024.6.X: move to subscriptions
        # remove all existing sensor subscriptions
        _LOGGER.debug("[update_subscriptions]: removing all sensor subscriptions")
        for s in self._sensor_subscriptions:
            with contextlib.suppress(Exception):
                s()

        # reset last calculation data
        mappings = await self.store.async_get_mappings()
        async with asyncio.TaskGroup() as tg:
            for mapping in mappings:
                mapping[const.MAPPING_DATA_LAST_CALCULATION] = {}
                tg.create_task(
                    self.store.async_update_mapping(
                        mapping[const.MAPPING_ID],
                        {const.MAPPING_DATA_LAST_CALCULATION: {}},
                    )
                )

        # check if continuous updates are enabled, if not, skip this
        # and log a debug message
        if config is None:
            config = await self.store.async_get_config()
        if not config.get(const.CONF_CONTINUOUS_UPDATES):
            _LOGGER.debug(
                "[update_subscriptions]: continuous updates are disabled, skipping"
            )
            return

        # subscribe to all sensors
        self._sensors_to_subscribe_to = await self.get_sensors_to_subscribe_to()

        if self._sensors_to_subscribe_to is not None:
            for s in self._sensors_to_subscribe_to:
                _LOGGER.debug("[update_subscriptions]: subscribing to %s", s)
                self._sensor_subscriptions.append(
                    async_track_state_change_event(
                        self.hass,
                        s,
                        self.async_sensor_state_changed,
                    )
                )

    async def get_sensors_to_subscribe_to(self):
        """Return a list of sensor entity IDs to subscribe to for state changes."""
        zones = await self.store.async_get_zones()
        mappings = await self._get_unique_mappings_for_automatic_zones(zones)
        sensors_to_subscribe_to = []
        # loop over the mappings and store sensor data
        for mapping_id in mappings:
            (
                owm_in_mapping,
                sensor_in_mapping,
                static_in_mapping,
            ) = self.check_mapping_sources(mapping_id=mapping_id)
            mapping = self.store.get_mapping(mapping_id)
            if mapping is None:
                _LOGGER.debug(
                    "[get_sensors_to_subscribe_to]: mapping %s: is None",
                    mapping_id,
                )
                continue

            _LOGGER.debug(
                "[get_sensors_to_subscribe_to]: mapping %s: %s",
                mapping_id,
                mapping[const.MAPPING_MAPPINGS],
            )
            if sensor_in_mapping:
                for key, the_map in mapping[const.MAPPING_MAPPINGS].items():
                    _LOGGER.debug("[get_sensors_to_subscribe_to]: %s %s", key, the_map)
                    if not isinstance(the_map, str):
                        if the_map.get(
                            const.MAPPING_CONF_SOURCE
                        ) in const.MAPPING_CONF_SENSOR_BACKED_SOURCES and the_map.get(
                            const.MAPPING_CONF_SENSOR
                        ):
                            # this mapping maps to a sensor, so retrieve its value from HA
                            if (
                                the_map.get(const.MAPPING_CONF_SENSOR)
                                not in sensors_to_subscribe_to
                            ):
                                sensors_to_subscribe_to.append(
                                    the_map.get(const.MAPPING_CONF_SENSOR)
                                )
                            else:
                                _LOGGER.debug(
                                    "[get_sensors_to_subscribe_to]: already added"
                                )
                        else:
                            _LOGGER.debug(
                                "[get_sensors_to_subscribe_to]: not mapped to a sensor"
                            )
                    else:
                        _LOGGER.debug(
                            "[get_sensors_to_subscribe_to]: the_map is a str, skipping"
                        )
            else:
                _LOGGER.debug("[get_sensors_to_subscribe_to]: sensor not in mapping")

        return sensors_to_subscribe_to

    async def async_sensor_state_changed(
        self, event: Event
    ) -> None:  # old signature: entity, old_state, new_state):
        """Handle a sensor state change event."""
        timestamp = _datetime.now()

        # old_state_obj = event.data.get("old_state")
        new_state_obj: State | None = event.data.get("new_state")
        if new_state_obj is None:
            return
        entity = event.data.get("entity_id")
        the_new_state = new_state_obj.state

        # ignore states that don't have an actual value
        if new_state_obj.state in [None, STATE_UNKNOWN, STATE_UNAVAILABLE]:
            _LOGGER.debug(
                "[async_sensor_state_changed]: new state for %s is %s, ignoring",
                entity,
                the_new_state,
            )
            return
        _LOGGER.debug(
            "[async_sensor_state_changed]: new state for %s is %s",
            entity,
            the_new_state,
        )

        # get sensor debounce time from config
        debounce = 0
        the_config = await self.store.async_get_config()
        if the_config[const.CONF_SENSOR_DEBOUNCE]:
            debounce = int(the_config[const.CONF_SENSOR_DEBOUNCE])
            _LOGGER.debug(
                "[async_sensor_state_changed]: sensor debounce is %s ms", debounce
            )

        # get the mapping that uses this sensor
        mappings = await self.store.async_get_mappings()
        recorded = False
        for mapping in mappings:
            if not mapping.get(const.MAPPING_MAPPINGS):
                continue
            uses_entity = False
            for key, val in mapping.get(const.MAPPING_MAPPINGS).items():
                if isinstance(val, str) or val.get(const.MAPPING_CONF_SENSOR) != entity:
                    continue
                uses_entity = True

                # add the mapping data with the new sensor value
                # conversion to metric
                try:
                    reading = self._sensor_reading_to_metric(
                        key, val, the_new_state, self.hass.states.get(entity)
                    )
                except (ValueError, TypeError) as ex:
                    # A glitch or a state that is not a number: left out, so
                    # one bad sample cannot set the day's maximum.
                    _LOGGER.warning("Reading of sensor %s left out: %s", entity, ex)
                    continue
                mapping_data = mapping.get(const.MAPPING_DATA) or []
                mapping_data.append(
                    {
                        key: reading,
                        const.RETRIEVED_AT: timestamp,
                    }
                )
                # store the value in the last entry
                data_last_entry = mapping.get(const.MAPPING_DATA_LAST_ENTRY)
                if not isinstance(data_last_entry, dict):
                    data_last_entry = {}
                data_last_entry[key] = mapping_data[-1][key]
                changes = {
                    const.MAPPING_DATA: mapping_data,
                    const.MAPPING_DATA_LAST_ENTRY: data_last_entry,
                }
                await self.store.async_update_mapping(
                    mapping.get(const.MAPPING_ID), changes
                )
                recorded = True
                _LOGGER.debug(
                    "[async_sensor_state_changed]: updated sensor group %s %s",
                    mapping.get(const.MAPPING_ID),
                    key,
                )

            if not uses_entity:
                # This group does not read the sensor that changed. Updating it
                # anyway appended a static record and recalculated its zones on
                # every change of any sensor of any group.
                continue
            mapping_id = mapping.get(const.MAPPING_ID)
            if debounce > 0:
                # Cancel any previously scheduled update for this mapping
                if mapping_id in self._debounced_update_cancel:
                    _LOGGER.debug(
                        "[async_sensor_state_changed]: cancelling previously scheduled update for mapping_id=%s",
                        mapping_id,
                    )
                    self._debounced_update_cancel[mapping_id]()
                    del self._debounced_update_cancel[mapping_id]

                # Schedule the update for this mapping
                _LOGGER.debug(
                    "[async_sensor_state_changed]: scheduling update in %s ms for mapping_id=%s",
                    debounce,
                    mapping_id,
                )
                self._debounced_update_cancel[mapping_id] = async_call_later(
                    self.hass,
                    timedelta(milliseconds=debounce),
                    lambda now, mid=mapping_id: (
                        _LOGGER.debug("[debounce lambda] Fired for mapping_id=%s", mid),
                        self.hass.loop.call_soon_threadsafe(
                            lambda: self.hass.async_create_task(
                                self.async_continuous_update_for_mapping(mid)
                            )
                        ),
                        self._debounced_update_cancel.pop(
                            mid, None
                        ),  # Remove after firing
                    )[-1],
                )
            else:
                _LOGGER.debug(
                    "[async_sensor_state_changed]: no debounce, doing update now for mapping_id=%s",
                    mapping_id,
                )
                await self.async_continuous_update_for_mapping(mapping_id)

        if recorded:
            # The Info page reads this reading at its next refresh, the live
            # bucket entities only heard of it at the next group update, often
            # the hourly weather fetch (#1052). Throttled, see live_estimate.py.
            self.async_request_live_refresh()

    async def async_continuous_update_for_mapping(self, mapping_id):
        """Perform a continuous update for a specific mapping if it does not use a weather service.

        Args:
            mapping_id: The ID of the mapping to update.

        This method checks if the mapping uses a weather service to avoid unnecessary API calls,
        and if not, updates and calculates all automatic zones that use this mapping, assuming their modules do not use forecasting.

        """
        self._debounced_update_cancel.pop(mapping_id, None)

        if mapping_id is None:
            return
        mapping = self.store.get_mapping(mapping_id)
        if mapping is None:
            return

        _LOGGER.info(
            "[async_continuous_update_for_mapping] considering sensor group %s",
            mapping_id,
        )
        (
            weather_service_in_mapping,
            sensor_in_mapping,
            static_in_mapping,
        ) = self.check_mapping_sources(mapping_id)
        if weather_service_in_mapping:
            _LOGGER.info(
                "[async_continuous_update_for_mapping] sensor group uses weather service, skipping automatic update to avoid API calls that can incur costs"
            )
            return

        # add static sensor values
        if static_in_mapping:
            static_values = self.build_static_values_for_mapping(mapping)
            mapping_data = mapping.get(const.MAPPING_DATA) or []
            mapping_data.append(static_values)
            await self.store.async_update_mapping(
                mapping_id,
                {
                    const.MAPPING_DATA: mapping_data,
                },
            )
            _LOGGER.debug(
                "[async_continuous_update_for_mapping]: added static values %s",
                static_values,
            )

        if not const.CONTINUOUS_UPDATES_RECALCULATE:
            # Recording is all this option does now: the readings stay in the
            # buffer for the scheduled calculation to consume.
            _LOGGER.debug(
                "[async_continuous_update_for_mapping] sensor group %s: recorded, "
                "not calculating again",
                mapping_id,
            )
            return

        # Each zone reads its own window of the group's buffer and records how
        # far it got, as the scheduled calculation does. This aggregated the
        # buffer once for the whole group, calculated every zone without
        # advancing its mark, then emptied the buffer only when every zone of
        # the group had been calculated: a manual or disabled zone sharing the
        # group kept it from ever being emptied, and each update counted the
        # whole of it again for the others, the same rain credited at every
        # sensor change.
        # calculate each zone in this mapping
        zones = await self._get_zones_that_use_this_mapping(mapping_id)
        for z in zones:
            zone = self.store.get_zone(z)
            if zone is None or zone.get(const.ZONE_STATE) != const.ZONE_STATE_AUTOMATIC:
                _LOGGER.info(
                    "[async_continuous_update_for_mapping] zone %s is not automatic, skipping",
                    z,
                )
                continue
            module_id = self.module_id_for_zone(zone)
            if module_id is None:
                _LOGGER.info(
                    "[async_continuous_update_for_mapping] zone %s has no module, skipping",
                    z,
                )
                continue

            # check the module is not pyeto or if it is, that it does not use forecasting
            mod = self.store.get_module(module_id)
            if mod is None:
                continue

            can_calculate = False
            if mod.get(const.MODULE_NAME) != "PyETO":
                can_calculate = True
                _LOGGER.info(
                    "[async_continuous_update_for_mapping]: module is not PyETO, so we can calculate for zone %s",
                    zone.get(const.ZONE_ID),
                )
            else:
                # module is PyETO. Check the config for forecast days == 0
                _LOGGER.debug(
                    "[async_continuous_update_for_mapping]: module is PyETO, checking config"
                )
                if mod.get(const.MODULE_CONFIG):
                    _LOGGER.debug(
                        "[async_continuous_update_for_mapping]: module has config: %s",
                        mod.get(const.MODULE_CONFIG),
                    )
                    _LOGGER.debug(
                        "[async_continuous_update_for_mapping]: mod.get(forecast_days,0) returns forecast_days: %s",
                        mod.get(const.MODULE_CONFIG).get(
                            const.CONF_PYETO_FORECAST_DAYS, 0
                        ),
                    )
                    # there is a config on the module, so let's check it
                    if (
                        mod.get(const.MODULE_CONFIG).get(
                            const.CONF_PYETO_FORECAST_DAYS, 0
                        )
                        == 0
                        or mod.get(const.MODULE_CONFIG).get(
                            const.CONF_PYETO_FORECAST_DAYS
                        )
                        == "0"
                        or mod.get(const.MODULE_CONFIG).get(
                            const.CONF_PYETO_FORECAST_DAYS
                        )
                        is None
                    ):
                        can_calculate = True
                        _LOGGER.info(
                            "Checked config for PyETO module on zone %s, forecast_days==0 or None, so we can calculate",
                            zone.get(const.ZONE_ID),
                        )
                    else:
                        _LOGGER.info(
                            "Checked config for PyETO module on zone %s, forecast_days>0, skipping to avoid API calls that can incur costs",
                            zone.get(const.ZONE_ID),
                        )
                else:
                    # default config for pyeto is forecast = 0, since there is no config we can calculate
                    can_calculate = True
                    _LOGGER.info(
                        "[async_continuous_update_for_mapping] for sensor group %s: sensor group does use weather service, skipping automatic update to avoid API calls that can incur costs",
                        mapping_id,
                    )

            _LOGGER.debug(
                "[async_continuous_update_for_mapping]: can_calculate: %s",
                can_calculate,
            )
            if can_calculate:
                # get the zone and calculate
                _LOGGER.debug(
                    "[async_continuous_update_for_mapping] for sensor group %s: calculating zone %s",
                    mapping_id,
                    zone.get(const.ZONE_ID),
                )
                weatherdata = await self.apply_aggregates_to_mapping_data(
                    mapping, True, since=self.zone_window_start(zone)
                )
                if not weatherdata:
                    _LOGGER.debug(
                        "[async_continuous_update_for_mapping] zone %s: no new data",
                        z,
                    )
                    continue
                await self.async_calculate_zone(
                    z, weatherdata, delete_weather_data=True, prune=False
                )
            else:
                _LOGGER.info(
                    "[async_continuous_update_for_mapping] for sensor group %s: zone %s has module %s that uses forecasting, skipping to avoid API calls that can incur costs",
                    mapping_id,
                    z,
                    mod.get(const.MODULE_NAME),
                )

        # Drop what every zone of the group has read, as the scheduled
        # calculation does, instead of emptying the buffer.
        await self.prune_consumed_readings(mapping_id)

    def _settings(self, changes):
        """The stored configuration with a change set applied on top.

        Callers may send only the field they changed: the switch and number
        entities do, and the REST schema marks every key optional. The
        schedulers need several fields at once, so they read them from here.
        What they write is still exactly what they were given, so a partial
        change stays partial and never overwrites a field another writer owns,
        such as the valve runs the runner records while a run is under way.
        """
        return {**self.store.get_config(), **(changes or {})}

    async def set_up_auto_calc_time(self, data, save=True):
        """Set up the automatic calculation time for Smart Irrigation based on configuration data.

        ``save``: store ``data`` too, as a settings change does; not at setup,
        where ``data`` is a copy of the whole configuration.
        """
        # Read the settings before touching the tracker. It used to be cancelled
        # first and the fields indexed after, so a caller sending only what it
        # changed raised a KeyError with the nightly calculation already gone,
        # and nothing re-registered it until a restart (#844).
        settings = self._settings(data)
        # "Just before each start" keeps the daily calculation as well.
        enabled = daily_calculation_on(settings)
        calc_time = settings.get(const.CONF_CALC_TIME)
        # unsubscribe from any existing track_time_changes
        if self._track_auto_calc_time_unsub:
            self._track_auto_calc_time_unsub()
            self._track_auto_calc_time_unsub = None
        if enabled:
            # make sure to unsub any existing and add for calc time
            if check_time(calc_time):
                # make sure we track this time and at that moment trigger the refresh of all modules of all zones that are on automatic
                timesplit = calc_time.split(":")
                self._track_auto_calc_time_unsub = async_track_time_change(
                    self.hass,
                    self._async_calculate_all,
                    hour=timesplit[0],
                    minute=timesplit[1],
                    second=0,
                )
                _LOGGER.info("Scheduled auto calculate for %s", calc_time)
            else:
                _LOGGER.warning(
                    "Scheduled auto calculate time is not valid: %s",
                    calc_time,
                )
                # raise ValueError("Time is not a valid time")
        else:
            # set OWM client cache to 0
            if self._WeatherServiceClient:
                self._WeatherServiceClient.cache_seconds = 0
            # remove all time trackers
            if self._track_auto_calc_time_unsub:
                self._track_auto_calc_time_unsub()
                self._track_auto_calc_time_unsub = None
            if save:
                await self.store.async_update_config(data)

    async def set_up_auto_clear_time(self, data, save=True):
        """No longer schedules anything, and deliberately so.

        Clearing the weather data on a timer existed to stop the buffer growing
        without end. It is not needed for that any more: each zone records how
        far it has read, the buffer is pruned to the slowest reader after every
        calculation, and readings are capped at a week regardless.

        What it still did was destroy readings nobody had consumed. The clear
        ran at a fixed time while the calculation time is the user's to choose,
        so anyone who moved their calculation earlier silently lost everything
        collected between the two, every night, and their next calculation was
        short by that much evaporation. A calculation at 18:55 against the
        default 23:59 clear threw away five hours a day.

        The setting is left in place rather than migrated away, so nothing
        breaks, and the manual "clear all weather data" action still works for a
        deliberate reset.
        """
        if self._track_auto_clear_time_unsub:
            self._track_auto_clear_time_unsub()
            self._track_auto_clear_time_unsub = None
        if data.get(const.CONF_AUTO_CLEAR_ENABLED):
            _LOGGER.info(
                "Automatic clearing of weather data is no longer scheduled: the "
                "calculation consumes what it uses and the buffer is pruned to "
                "the zone that has read least. Nothing is lost by it being off"
            )
        if save:
            await self.store.async_update_config(data)

    async def track_update_time(self, *args):
        """Track and schedule periodic updates for Smart Irrigation based on configuration."""
        # The delayed call that got us here has run; drop its stale handle.
        self._track_auto_update_delay_unsub = None
        # Do an immediate update only when Home Assistant is already running
        # (e.g. the user just changed a setting). Skip it during start-up, when
        # source sensors may not have a value yet and would poison the data.
        if self.hass.is_running:
            self.hass.async_create_task(self._async_update_all())
        # use async_track_time_interval
        data = await self.store.async_get_config()
        the_time_delta = None
        interval = int(data[const.CONF_AUTO_UPDATE_INTERVAL])
        if data[const.CONF_AUTO_UPDATE_SCHEDULE] == const.CONF_AUTO_UPDATE_DAILY:
            # track time X days
            the_time_delta = timedelta(days=interval)
        elif data[const.CONF_AUTO_UPDATE_SCHEDULE] == const.CONF_AUTO_UPDATE_HOURLY:
            # track time X hours
            the_time_delta = timedelta(hours=interval)
        elif data[const.CONF_AUTO_UPDATE_SCHEDULE] == const.CONF_AUTO_UPDATE_MINUTELY:
            # track time X minutes
            the_time_delta = timedelta(minutes=interval)
        # update cache for OWMClient to time delta in seconds -1
        if self._WeatherServiceClient:
            self._WeatherServiceClient.cache_seconds = (
                the_time_delta.total_seconds() - 1
            )

        if self._track_auto_update_time_unsub:
            self._track_auto_update_time_unsub()
            self._track_auto_update_time_unsub = None
        self._track_auto_update_time_unsub = async_track_time_interval(
            self.hass, self._async_update_all, the_time_delta
        )
        _LOGGER.info("Scheduled auto update time interval for each %s", the_time_delta)

    async def _get_unique_mappings_for_automatic_zones(self, zones):
        mappings = [
            zone.get(const.ZONE_MAPPING)
            for zone in zones
            if zone.get(const.ZONE_STATE) == const.ZONE_STATE_AUTOMATIC
        ]
        # remove duplicates
        return list(set(mappings))

    async def _get_zones_that_use_this_mapping(self, mapping):
        """Return a list of zone IDs that use the specified mapping."""
        return [
            z.get(const.ZONE_ID)
            for z in await self.store.async_get_zones()
            if z.get(const.ZONE_MAPPING) == mapping
        ]

    async def _async_update_zone(self, zone_id):
        """Collect a weather reading for the sensor group of one zone."""
        _LOGGER.info("Updating weather data for zone %s", zone_id)
        zone = self.store.get_zone(zone_id)
        if not zone:
            raise SmartIrrigationError(f"Zone {zone_id} not found")
        mapping_id = zone.get(const.ZONE_MAPPING)
        if mapping_id is not None:
            await self._async_record_weather_for_mapping(mapping_id)

    async def _async_update_all(self, *args):
        """Collect a weather reading for every sensor group automatic zones use.

        With continuous updates on, a group fed only by sensors is already
        recorded as its sensors change, so only groups that need the weather
        service are read here.
        """
        _LOGGER.info("Updating weather data for all automatic zones")
        zones = await self.store.async_get_zones()
        mappings = await self._get_unique_mappings_for_automatic_zones(zones)
        the_config = await self.store.async_get_config()
        for mapping_id in mappings:
            owm_in_mapping, _sensor, _static = self.check_mapping_sources(
                mapping_id=mapping_id
            )
            if the_config.get(const.CONF_CONTINUOUS_UPDATES) and not owm_in_mapping:
                _LOGGER.debug(
                    "Continuous updates are enabled, skipping sensor group %s: it "
                    "does not use the weather service and is recorded as its "
                    "sensors change",
                    mapping_id,
                )
                continue
            try:
                await self._async_record_weather_for_mapping(mapping_id)
            except Exception as ex:  # noqa: BLE001 - one group, not the whole pass
                # A weather-service error (OpenWeatherMap raises on a bad
                # response) used to escape here and leave every group after
                # this one without a reading for the hour.
                _LOGGER.error(
                    "Could not record the weather for sensor group %s: %s",
                    mapping_id,
                    ex,
                )
        if the_config.get(const.CONF_RECALCULATE_BEFORE_START):
            # Calculated again just before the start, the length of the run the
            # start is placed for is the live estimate, and it moves as the day
            # dries the zones. Placed again, it stays what the start will find.
            try:
                await self.register_start_event()
            except Exception as ex:  # noqa: BLE001 - the readings are already kept
                _LOGGER.debug("Could not place the start again: %s", ex)

    async def _async_record_weather_for_mapping(self, mapping_id):
        """Read a sensor group's sources once and append the reading to its buffer.

        This was two copies, one for a zone and one for all zones, that had
        drifted apart: the one for a zone stamped the group's last update and
        the other did not, it refreshed only the zone asked about although the
        buffer is shared by every zone of the group, and it notified the
        entities with the whole zone where they compare its id.
        """
        mapping = self.store.get_mapping(mapping_id)
        if mapping is None:
            _LOGGER.warning(
                "[update] Unable to find sensor group with id: %s", mapping_id
            )
            return
        (
            owm_in_mapping,
            sensor_in_mapping,
            static_in_mapping,
        ) = self.check_mapping_sources(mapping_id=mapping_id)
        weatherdata = None
        service_fetched = False
        if self.use_weather_service and owm_in_mapping:
            try:
                weatherdata = await self.hass.async_add_executor_job(
                    self._WeatherServiceClient.get_data
                )
            except Exception as e:  # noqa: BLE001 - the sensors are still read
                # OpenWeatherMap raises where the others return None: the
                # group's own sensors were lost with it for that poll.
                if not (sensor_in_mapping or static_in_mapping):
                    raise
                _LOGGER.warning(
                    "[update] sensor group %s: the weather service failed (%s); "
                    "its own sensors are still recorded",
                    mapping_id,
                    e,
                )
                weatherdata = None
            if weatherdata is not None:
                service_fetched = True
                self._warn_rain_from_a_service_without_it(mapping)
                # A copy: OpenWeatherMap and Pirate Weather hand back their
                # cached dict itself, the same object for every group read in
                # the same pass. Each group then edited it (its sensors merged
                # in, sensor-sourced keys removed, the timestamp) and stored it,
                # so one group's record could carry another's greenhouse sensor.
                weatherdata = dict(weatherdata)
                # Rain the group does not take from anywhere is not taken from
                # the service either: a field set to "none" kept the service's
                # rain in the record, and the calculation, which reads what the
                # record holds, booked it.
                sources = mapping.get(const.MAPPING_MAPPINGS) or {}
                for key in (
                    const.MAPPING_PRECIPITATION,
                    const.MAPPING_CURRENT_PRECIPITATION,
                ):
                    conf = sources.get(key)
                    source = (
                        conf.get(const.MAPPING_CONF_SOURCE)
                        if isinstance(conf, dict)
                        else conf
                    )
                    if source == const.MAPPING_CONF_SOURCE_NONE:
                        weatherdata.pop(key, None)

        if sensor_in_mapping:
            sensor_values = self.build_sensor_values_for_mapping(mapping)
            # A sensor-sourced field must come ONLY from its sensor, never
            # fall back to weather service data. Strip these keys from the
            # weather data first: an unavailable sensor (zha not yet loaded
            # at startup, or a runtime dropout) is then omitted from the
            # record instead of silently storing the weather value as if it
            # were the sensor reading.
            if weatherdata:
                for k in self._get_sensor_sourced_keys(mapping):
                    if k not in sensor_values and weatherdata.pop(k, None) is not None:
                        _LOGGER.warning(
                            "[update] sensor group %s: '%s' is sensor-sourced but its sensor is unavailable; omitting from this record (no weather-data fallback)",
                            mapping_id,
                            k,
                        )
            weatherdata = await self.merge_weatherdata_and_sensor_values(
                weatherdata, sensor_values
            )
        if static_in_mapping:
            static_values = self.build_static_values_for_mapping(mapping)
            weatherdata = await self.merge_weatherdata_and_sensor_values(
                weatherdata, static_values
            )
        if weatherdata is not None and (sensor_in_mapping or static_in_mapping):
            # A pressure marked relative is brought to the site's height; the
            # weather service clients do that themselves. The site is the one
            # the calculation uses, manual coordinates included.
            pressure_conf = (mapping.get(const.MAPPING_MAPPINGS) or {}).get(
                const.MAPPING_PRESSURE
            ) or {}
            if (
                isinstance(pressure_conf, dict)
                and pressure_conf.get(const.MAPPING_CONF_PRESSURE_TYPE)
                == const.MAPPING_CONF_PRESSURE_RELATIVE
            ):
                elevation = getattr(self, "_elevation", None)
                if elevation is None:
                    elevation = self.hass.config.as_dict().get(CONF_ELEVATION)
                if const.MAPPING_PRESSURE in weatherdata:
                    weatherdata[const.MAPPING_PRESSURE] = relative_to_absolute_pressure(
                        weatherdata[const.MAPPING_PRESSURE], elevation
                    )
                else:
                    weatherdata[const.MAPPING_PRESSURE] = altitudeToPressure(elevation)

        if weatherdata is None:
            _LOGGER.warning(
                "[update] No weather data to parse for sensor group %s", mapping_id
            )
            return

        now = _datetime.now()
        weatherdata[const.RETRIEVED_AT] = now
        mapping_data = mapping.get(const.MAPPING_DATA)
        if not isinstance(mapping_data, list):
            # "[]" was the stored default until v2026.9.2, so a group that has
            # never been updated carries it: empty, not corrupt (#846).
            if mapping_data not in (None, "", "[]", []):
                _LOGGER.error(
                    "[update]: sensor group %s buffer is of unexpected type: %s",
                    mapping_id,
                    type(mapping_data).__name__,
                )
            mapping_data = []
        mapping_data.append(weatherdata)
        _LOGGER.debug(
            "[update] sensor group %s new weatherdata: %s", mapping_id, weatherdata
        )
        changes = {
            const.MAPPING_DATA: mapping_data,
            const.MAPPING_DATA_LAST_UPDATED: now,
        }
        if service_fetched:
            # The service's own stamp: the group's last update also moves when
            # only its sensors were read, and a service that had stopped
            # answering looked alive in a group that has sensors too.
            changes[const.MAPPING_DATA_LAST_SERVICE_FETCH] = now
        await self.store.async_update_mapping(mapping_id, changes)
        # The buffer is the group's, so every zone reading it is refreshed.
        for zone_id in await self._get_zones_that_use_this_mapping(mapping_id):
            # The readings this zone has not read yet. The buffer also keeps
            # the last day of readings every zone has read, for a short window
            # to read a day's weather from, and counting those looked like a
            # buffer that was never pruned (#867).
            zone = self.store.get_zone(zone_id) or {}
            unread = self._readings_after(mapping_data, self.zone_window_start(zone))
            changes_to_zone = {
                const.ZONE_LAST_UPDATED: now,
                const.ZONE_NUMBER_OF_DATA_POINTS: len(unread),
            }
            await self.store.async_update_zone(zone_id, changes_to_zone)
            async_dispatcher_send(self.hass, const.DOMAIN + "_config_updated", zone_id)

    async def async_update_module_config(
        self, module_id: int | None = None, data: dict | None = None
    ):
        """Update, create, or delete a module configuration.

        Args:
            module_id: The ID of the module to update or delete.
            data: The configuration data for the module.

        """
        if data is None:
            data = {}
        if module_id is not None:
            module_id = int(module_id)
        if const.ATTR_REMOVE in data:
            # delete a module
            module = self.store.get_module(module_id)
            if not module:
                return
            await self.store.async_delete_module(module_id)
        elif module_id is not None and self.store.get_module(module_id):
            # modify a module
            await self.store.async_update_module(module_id, data)
            async_dispatcher_send(
                self.hass, const.DOMAIN + "_config_updated", module_id
            )
        else:
            # create a module
            await self.store.async_create_module(data)
            await self.store.async_get_config()

    async def async_update_mapping_config(
        self, mapping_id: int | None = None, data: dict | None = None
    ):
        """Update, create, or delete a mapping configuration.

        Args:
            mapping_id: The ID of the mapping to update or delete.
            data: The configuration data for the mapping.

        """
        _LOGGER.debug(
            "[async_update_mapping_config]: update for mapping %s, data: %s",
            mapping_id,
            data,
        )
        if data is None:
            data = {}
        if mapping_id is not None:
            mapping_id = int(mapping_id)
        if const.ATTR_REMOVE in data:
            # delete a mapping
            res = self.store.get_mapping(mapping_id)
            if not res:
                return
            await self.store.async_delete_mapping(mapping_id)
        elif mapping_id is not None and (stored := self.store.get_mapping(mapping_id)):
            # modify a mapping
            if mapping_sources_changed(
                stored.get(const.MAPPING_MAPPINGS), data.get(const.MAPPING_MAPPINGS)
            ):
                # Readings buffered from the old source are not comparable with
                # the new one's. Left in place, a difference-based aggregate
                # reads the switch itself as one enormous step: moving a rain
                # gauge from a rate to a cumulative total is the usual way in.
                _LOGGER.info(
                    "Sensor group %s changed data source, clearing its buffered "
                    "readings so the switch is not read as a measurement",
                    mapping_id,
                )
                data = {
                    **data,
                    const.MAPPING_DATA: [],
                    const.MAPPING_DATA_LAST_ENTRY: {},
                    const.MAPPING_DATA_LAST_CALCULATION: {},
                }
            await self.store.async_update_mapping(mapping_id, data)
            async_dispatcher_send(
                self.hass, const.DOMAIN + "_config_updated", mapping_id
            )
        else:
            # create a mapping
            await self.store.async_create_mapping(data)
            await self.store.async_get_config()

        # update the list of sensors to follow - then unsubscribe / subscribe
        await self.update_subscriptions()

    def check_mapping_sources(self, mapping_id):
        """Check which data sources (weather service, sensor, static value) are present in a mapping.

        Args:
            mapping_id: The ID of the mapping to check.

        Returns:
            Tuple of booleans: (owm_in_mapping, sensor_in_mapping, static_in_mapping)

        """
        owm_in_mapping = False
        sensor_in_mapping = False
        static_in_mapping = False
        if mapping_id is not None:
            mapping = self.store.get_mapping(mapping_id)
            if mapping is not None:
                for the_map in mapping[const.MAPPING_MAPPINGS].values():
                    if not isinstance(the_map, str):
                        if (
                            the_map.get(const.MAPPING_CONF_SOURCE)
                            == const.MAPPING_CONF_SOURCE_WEATHER_SERVICE
                        ):
                            owm_in_mapping = True
                        if (
                            the_map.get(const.MAPPING_CONF_SOURCE)
                            in const.MAPPING_CONF_SENSOR_BACKED_SOURCES
                        ):
                            sensor_in_mapping = True
                        if (
                            the_map.get(const.MAPPING_CONF_SOURCE)
                            == const.MAPPING_CONF_SOURCE_STATIC_VALUE
                        ):
                            static_in_mapping = True
            else:
                _LOGGER.debug(
                    "[check_mapping_sources] sensor group %s is None", mapping_id
                )
            _LOGGER.debug(
                "check_mapping_sources for mapping_id %s returns OWM: %s, sensor: %s, static: %s",
                mapping_id,
                owm_in_mapping,
                sensor_in_mapping,
                static_in_mapping,
            )
        return owm_in_mapping, sensor_in_mapping, static_in_mapping

    def _get_sensor_sourced_keys(self, mapping):
        """Return the set of mapping field keys whose source is a sensor.

        Used so a sensor-sourced field never silently falls back to weather
        service data when its sensor is unavailable (see _async_update_zone /
        _async_update_all): these keys are stripped from the weather data
        before merging the sensor values.
        """
        keys = set()
        if mapping is not None:
            for key, the_map in mapping[const.MAPPING_MAPPINGS].items():
                if not isinstance(the_map, str) and (
                    the_map.get(const.MAPPING_CONF_SOURCE)
                    in const.MAPPING_CONF_SENSOR_BACKED_SOURCES
                ):
                    keys.add(key)
        return keys

    def radiation_from_illuminance(self, lux, the_map, when=None):
        """Turn a light reading in lux into shortwave radiation in W/m2.

        Illuminance is what the eye sees, radiation is what drives evaporation,
        and daylight relates the two by its luminous efficacy, which moves with
        the sky: see ``illuminance`` for the model, which takes the place of the
        sun and the clearness of the sky. The panel offers no setting for it. A
        figure an earlier version stored for the group is still honoured, and
        so is the middle of the range when the position of the sun is unknown.
        """
        stored = (the_map or {}).get(const.MAPPING_CONF_LUMINOUS_EFFICACY)
        try:
            stored = float(stored)
        except (TypeError, ValueError):
            stored = None
        if stored is not None and stored > 0:
            return float(lux) / stored

        latitude = getattr(self, "_effective_latitude", None)
        longitude = getattr(self, "_effective_longitude", None)
        if not isinstance(latitude, (int, float)) or not isinstance(
            longitude, (int, float)
        ):
            return float(lux) / illuminance.default_luminous_efficacy()

        moment = when or dt_util.utcnow()
        doy = moment.timetuple().tm_yday
        hour_utc = moment.hour + moment.minute / 60.0 + moment.second / 3600.0
        sin_elevation = solar_elevation_sin(latitude, longitude, doy, hour_utc, 0.0)
        return illuminance.radiation_from_illuminance(float(lux), sin_elevation, doy)

    # Home Assistant's unit strings, as the sensors report them, in the ones the
    # conversions know. Only those that differ are listed.
    _HA_UNITS = {
        "W/m²": const.UNIT_W_M2,
        "m/s": const.UNIT_MS,
        "mph": const.UNIT_MH,
        "kn": const.UNIT_KNOTS,
        "inHg": const.UNIT_INHG,
        "mbar": const.UNIT_MILLIBAR,
        "mm/h": const.UNIT_MMH,
        "in/h": const.UNIT_INCHH,
    }
    # The units the conversions know, which is what a sensor's own unit must be
    # to be used. Checked here rather than by trying the conversion, which logs
    # a warning for a unit it does not know on every reading.
    _KNOWN_UNITS = frozenset(
        {
            "°C",
            "°F",
            const.UNIT_MM,
            const.UNIT_INCH,
            const.UNIT_MMH,
            const.UNIT_INCHH,
            const.UNIT_MBAR,
            const.UNIT_MILLIBAR,
            const.UNIT_HPA,
            const.UNIT_PSI,
            const.UNIT_INHG,
            const.UNIT_KMH,
            const.UNIT_MS,
            const.UNIT_MH,
            const.UNIT_KNOTS,
            const.UNIT_W_M2,
            const.UNIT_W_SQFT,
            const.UNIT_MJ_DAY_M2,
            const.UNIT_MJ_DAY_SQFT,
        }
    )

    def _sensor_reading_to_metric(self, key, the_map, raw, state=None):
        """A sensor's reading in the unit the calculation works in, or None.

        One conversion for the scheduled update and the continuous one, which
        had their own: the continuous one did not know a light sensor has to
        be turned into radiation first, so a lux reading reached the solar
        radiation as a value no conversion knew.

        The unit is the sensor group's for that field. A group left without one,
        as the setup wizard creates them, took the unit system's default
        instead: a wind sensor in km/h was read as m/s, 3.6 times too strong,
        and a thermometer in F as C. The sensor's own unit is used then, when
        it is one the conversions know.
        """
        value = float(raw)
        unit = the_map.get(const.MAPPING_CONF_UNIT)
        if (
            the_map.get(const.MAPPING_CONF_SOURCE)
            == const.MAPPING_CONF_SOURCE_ILLUMINANCE
        ):
            value = self.radiation_from_illuminance(value, the_map)
            # The result is shortwave radiation, whatever unit the light
            # sensor itself reported in.
            unit = const.UNIT_W_M2
        elif not unit and state is not None:
            reported = (getattr(state, "attributes", None) or {}).get(
                "unit_of_measurement"
            )
            candidate = self._HA_UNITS.get(reported, reported)
            if candidate in self._KNOWN_UNITS:
                unit = candidate
        value = convert_mapping_to_metric(
            value, key, unit, self.hass.config.units is METRIC_SYSTEM
        )
        if key == const.MAPPING_WINDSPEED and value is not None:
            value = wind_at_two_metres(
                value, the_map.get(const.MAPPING_CONF_WIND_HEIGHT)
            )
        bounds = const.PLAUSIBLE_RANGES.get(key)
        if bounds is not None and value is not None:
            low, high = bounds
            if not low <= value <= high:
                raise ValueError(
                    f"{key} reading {value} is outside what a sensor can report "
                    f"({low} to {high})"
                )
        return value

    def _is_stale(self, key, state, entity_id=None) -> bool:
        """Whether a sensor's state is too old to be a reading of the moment.

        A helper that aggregates other sensors counts as fresh while its
        sources report (#1085).
        """
        if key not in const.STALE_FIELDS or state is None:
            return False
        stamp = last_report(self.hass, entity_id or "", state)
        if not isinstance(stamp, _datetime):
            return False
        age = dt_util.utcnow() - stamp
        return age > timedelta(hours=const.STALE_AFTER_HOURS)

    def build_sensor_values_for_mapping(self, mapping):
        """Build a dictionary of sensor values for a given mapping by retrieving and converting sensor states from Home Assistant.

        Args:
            mapping: The mapping dictionary containing sensor configuration.

        Returns:
            dict: A dictionary of sensor keys and their corresponding metric values.

        """
        sensor_values = {}
        for key, the_map in mapping[const.MAPPING_MAPPINGS].items():
            if not isinstance(the_map, str):
                source = the_map.get(const.MAPPING_CONF_SOURCE)
                if source in const.MAPPING_CONF_SENSOR_BACKED_SOURCES and the_map.get(
                    const.MAPPING_CONF_SENSOR
                ):
                    # this mapping maps to a sensor, so retrieve its value from HA
                    state = self.hass.states.get(the_map.get(const.MAPPING_CONF_SENSOR))
                    if state and self._is_stale(
                        key, state, the_map.get(const.MAPPING_CONF_SENSOR)
                    ):
                        _LOGGER.warning(
                            "Sensor %s has not reported for over %s hours; its "
                            "%s is left out of this reading",
                            the_map.get(const.MAPPING_CONF_SENSOR),
                            const.STALE_AFTER_HOURS,
                            key,
                        )
                    elif state:
                        try:
                            val = self._sensor_reading_to_metric(
                                key, the_map, state.state, state
                            )
                            # add val to sensor values, at debug logging level due to startup ordering issues
                            sensor_values[key] = val
                        except (ValueError, TypeError) as ex:
                            if state.state not in (STATE_UNKNOWN, STATE_UNAVAILABLE):
                                _LOGGER.warning(
                                    "Reading of sensor %s left out: %s",
                                    the_map.get(const.MAPPING_CONF_SENSOR),
                                    ex,
                                )

        return sensor_values

    def build_static_values_for_mapping(self, mapping):
        """Build a dictionary of static values for a given mapping by retrieving and converting static values.

        Args:
            mapping: The mapping dictionary containing static value configuration.

        Returns:
            dict: A dictionary of sensor keys and their corresponding static metric values.

        """
        static_values = {}
        for key, the_map in mapping[const.MAPPING_MAPPINGS].items():
            if not isinstance(the_map, str):
                if (
                    the_map.get(const.MAPPING_CONF_SOURCE)
                    == const.MAPPING_CONF_SOURCE_STATIC_VALUE
                    and the_map.get(const.MAPPING_CONF_STATIC_VALUE) is not None
                ):
                    # this mapping maps to a static value, so return its value
                    val = float(the_map.get(const.MAPPING_CONF_STATIC_VALUE))
                    # first check we are not in metric mode already.
                    if self.hass.config.units is not METRIC_SYSTEM:
                        val = convert_mapping_to_metric(
                            val, key, the_map.get(const.MAPPING_CONF_UNIT), False
                        )
                    # add val to sensor values
                    static_values[key] = val
        return static_values

    async def _start_window_at_bucket_assertion(self, zone_id, data):
        """Start the zone's next window at the moment its bucket is asserted.

        Setting the bucket says the soil is in a known state right now, which is
        what ``reset_bucket`` asserts at the end of the documented irrigation
        automation. Everything the weather did before that moment is part of
        what the assertion is about, the rain and the evaporation alike, but the
        next calculation's window would still span it and count it again on top
        of the value just asserted.

        This used to be handled for the rain alone, by recording how much the
        assertion superseded (#811), so the evaporation before it was still
        taken off: a bucket set at 15:00 lost the ET from the previous
        calculation to 15:00 a second time. Moving the zone's mark to now keeps
        both out of its next window, and the superseded rain is cleared so it
        is not taken off a window that no longer holds it.

        Nothing is needed on the closed-loop path: observed watering credits the
        bucket by the water applied rather than asserting a value, and the
        running balance already comes out right there.
        """
        if const.ATTR_NEW_BUCKET_VALUE not in data:
            return data
        if not self.store.get_zone(zone_id):
            return data
        return {
            **data,
            const.ZONE_LAST_CONSUMED_AT: _datetime.now(),
            const.ZONE_PRECIPITATION_SUPERSEDED: 0.0,
        }

    def _with_duration_of_bucket(self, zone_id, data: dict) -> dict:
        """The changes, with the duration the bucket set in them calls for.

        The duration is what the last calculation left. A bucket set by hand
        moved the deficit and left it behind: a zone at -9 mm past its 7 mm
        threshold read "irrigation needed" with a duration of 0, and a program
        step that waters the calculated duration watered nothing (#912). The
        bucket to duration maths of the calculation is applied to the new value,
        for an automatic zone, unless the change sets a duration itself.
        """
        if const.ZONE_DURATION in data:
            return data
        key = next(
            (
                k
                for k in (const.ATTR_NEW_BUCKET_VALUE, const.ZONE_BUCKET)
                if data.get(k) is not None
            ),
            None,
        )
        zone = self.store.get_zone(zone_id) if zone_id is not None else None
        if key is None or not zone:
            return data
        merged = {**zone, **data}
        if merged.get(const.ZONE_STATE) != const.ZONE_STATE_AUTOMATIC:
            return data
        try:
            bucket = float(data[key])
        except (TypeError, ValueError):
            return data
        maximum = merged.get(const.ZONE_MAXIMUM_BUCKET)
        if maximum is not None and bucket > maximum:
            bucket = float(maximum)
        return {**data, const.ZONE_DURATION: self.duration_from_bucket(merged, bucket)}

    async def async_update_zone_config(
        self, zone_id: int | None = None, data: dict | None = None
    ):
        """Update, create, or delete a zone configuration.

        Args:
            zone_id: The ID of the zone to update or delete.
            data: The configuration data for the mapping.

        Returns:
            The calculation result for the calculate branches, None otherwise.

        """
        _LOGGER.debug("[async_update_zone_config]: updating zone %s", zone_id)
        if data is None:
            data = {}
        result = None
        if zone_id is not None:
            zone_id = int(zone_id)
        if const.ATTR_REMOVE in data:
            # delete a zone
            zone = self.store.get_zone(zone_id)
            if not zone:
                return
            await self.store.async_delete_zone(zone_id)
            await self.async_remove_entity(zone_id)
            # Nothing left to advise about once the zone is gone.
            self.async_clear_throughput_issue(zone_id)
            self.async_clear_calculation_issue(zone_id)

        elif const.ATTR_CALCULATE in data:
            # calculate a specific zone
            _LOGGER.info("Calculating zone %s", zone_id)
            if data is not None:
                data.pop(const.ATTR_CALCULATE)
            dry_run = data.get(const.ATTR_DRY_RUN, False)
            # Forwarded as-is: async_calculate_zone is what enforces that a dry run
            # does not consume the collected data.
            delete_weather_data = data.get(const.ATTR_DELETE_WEATHER_DATA, True)

            # aggregate sensor data
            weatherdata = None
            zone = self.store.get_zone(zone_id)
            mapping_id = zone[const.ZONE_MAPPING]
            # A zone added on the Zones tab has no sensor group until one is
            # chosen; reading it as one raised, and the panel got a 500.
            mapping = (
                self.store.get_mapping(mapping_id) if mapping_id is not None else None
            ) or {}
            if mapping.get(const.MAPPING_DATA):
                # Only this zone's own window. The group's buffer belongs to
                # every zone reading it, so calculating one must not consume
                # the history the others have not read yet. A dry run does not
                # move the marker at all.
                # Through zone_window_start, which is the accessor for this and
                # handles a zone that has no mark yet or an unreadable one.
                # Parsing the stored value here instead logged a warning on the
                # first calculation of every new zone, and raised outright on a
                # value it could not read, where taking everything is the safe
                # answer and the one the emptied buffer used to leave behind.
                weatherdata = await self.apply_aggregates_to_mapping_data(
                    mapping,
                    persist=not dry_run,
                    since=self.zone_window_start(zone),
                )
            if weatherdata is None:
                # A fixed amount per day reads no weather: it is calculated
                # over the time since its last calculation, readings or not.
                weatherdata = self.fixed_amount_window(zone)
            if weatherdata is None and not mapping.get(const.MAPPING_DATA):
                _LOGGER.error(
                    "[async_update_zone_config] Error calculating zone %s: no sensor data available",
                    zone.get(const.ZONE_NAME),
                )
                if not dry_run:
                    await self.async_calculation_failed(
                        zone, NO_READINGS if mapping else NO_SENSOR_GROUP
                    )
                return
            if weatherdata is None:
                # Every reading in the buffer is one this zone has already
                # read: there is nothing new to calculate. Passing the empty
                # aggregate on made the calculation raise on it.
                _LOGGER.info(
                    "Zone %s has no readings since its last calculation; "
                    "nothing to calculate",
                    zone.get(const.ZONE_NAME),
                )
                return None

            # get forecast data if needed
            forecastdata = None
            modinst = await self.getModuleInstanceByID(self.module_id_for_zone(zone))
            if modinst and modinst.name == "PyETO" and modinst.forecast_days > 0:
                if self.use_weather_service:
                    forecastdata = await self._async_forecast_or_none()
                else:
                    _LOGGER.error(
                        "[async_update_zone_config] Error calculating zone %s: You have configured forecasting but there is no OWM API configured. Either configure the OWM API or stop using forecasting on the PyETO module",
                        zone.get(const.ZONE_NAME),
                    )
                    if not dry_run:
                        await self.async_calculation_failed(
                            zone, FORECAST_WITHOUT_SERVICE
                        )
                    return

            # By name: `prune` was added before `dry_run` in the signature, and
            # passed by position the dry run landed in `prune` and the
            # "simulation" wrote its result for real.
            result = await self.async_calculate_zone(
                zone_id,
                weatherdata,
                forecastdata,
                delete_weather_data=delete_weather_data,
                dry_run=dry_run,
            )
            if dry_run:
                # Nothing was written, so there is no new start event to register
                # and no valve subscription to refresh.
                return result
        elif const.ATTR_CALCULATE_ALL in data:
            # calculate all zones
            dry_run = data.get(const.ATTR_DRY_RUN, False)
            _LOGGER.info("Calculating all zones (dry_run=%s)", dry_run)
            data.pop(const.ATTR_CALCULATE_ALL)
            result = await self._async_calculate_all(
                delete_weather_data=True, dry_run=dry_run
            )
            if dry_run:
                return result

        elif const.ATTR_UPDATE in data:
            _LOGGER.info("Updating zone %s", zone_id)
            await self._async_update_zone(zone_id)
        elif const.ATTR_UPDATE_ALL in data:
            _LOGGER.info("Updating all zones")
            await self._async_update_all()
        elif const.ATTR_RESET_ALL_BUCKETS in data:
            # reset all buckets
            _LOGGER.info("Resetting all buckets")
            data.pop(const.ATTR_RESET_ALL_BUCKETS)
            await self.handle_reset_all_buckets(None)
        elif const.ATTR_CLEAR_ALL_WEATHERDATA in data:
            # clear all weatherdata
            _LOGGER.info("Clearing all weatherdata")
            data.pop(const.ATTR_CLEAR_ALL_WEATHERDATA)
            await self.handle_clear_weatherdata(None)
        elif zone_id is not None and self.store.get_zone(zone_id):
            # modify a zone
            data = await self._start_window_at_bucket_assertion(zone_id, data)
            data = self._with_duration_of_bucket(zone_id, data)
            entry = await self.store.async_update_zone(zone_id, data)
            zone = self.store.get_zone(zone_id) or {}
            if zone.get(const.ZONE_STATE) != const.ZONE_STATE_AUTOMATIC and zone.get(
                const.ZONE_CALCULATION_PROBLEM
            ):
                # Manual or disabled now: not calculated, so nothing stops it.
                await self.async_calculation_problem_cleared(zone_id)
            async_dispatcher_send(self.hass, const.DOMAIN + "_config_updated", zone_id)
            await self.update_subscriptions()
            # make sure to update the HA entity here by listening to this in sensor.py.
            # this should be called by changes from the UI (by user) or by a calculation module (updating a duration), which should be done in python
        else:
            # create a zone
            entry = await self.store.async_create_zone(data)

            async_dispatcher_send(self.hass, const.DOMAIN + "_register_entity", entry)

            await self.store.async_get_config()

        # update the start event
        _LOGGER.debug("calling register start event from async_update_zone_config")
        await self.register_start_event()

        # A zone's linked valve entity may have changed; refresh the observer.
        await self.async_setup_observed_watering()

        return result

    async def async_get_all_modules(self):
        """Get all ModuleEntries."""
        res = []
        mods = await self.hass.async_add_executor_job(loadModules, const.MODULE_DIR)
        for mod in mods:
            m = getattr(mods[mod]["module"], mods[mod]["class"])
            s = m(self.hass, None, {})
            res.append(
                {
                    "name": s.name,
                    "description": s.description,
                    "config": s.config,
                    "schema": s.schema_serialized(),
                }
            )
        return res

    async def async_remove_entity(self, zone_id: str):
        """Remove the entities and per-zone device for the given zone.

        Removing the per-zone device from the device registry cascades to every
        entity attached to it (bucket, ET, deficiency, drainage, multiplier,
        the calculate/reset/irrigate buttons, the binary sensors...). Without it
        the device and its child entities linger after the zone is deleted, with
        no way to remove them from the UI (#776).

        Args:
            zone_id: The ID of the zone whose entities/device should be removed.

        """
        entity_registry = er.async_get(self.hass)
        zone_id = int(zone_id)
        entity = self.hass.data[const.DOMAIN]["zones"].get(zone_id)
        if entity is not None:
            entity_registry.async_remove(entity.entity_id)
        self.hass.data[const.DOMAIN]["zones"].pop(zone_id, None)
        # Forget its other entities too, or a zone added again under the same
        # id would find them "already created", and the install-wide binary
        # sensors would still read the deleted zone's. A new zone takes the
        # highest id plus one, so deleting the last zone and adding one reuses
        # its id: without the buttons and the multiplier here, that zone had
        # neither until a restart.
        for registry in (
            "zone_child_sensors",
            "zone_binary_sensors",
            "zone_buttons",
            "multiplier_numbers",
            "zone_valves",
        ):
            (self.hass.data[const.DOMAIN].get(registry) or {}).pop(zone_id, None)

        # Remove the per-zone device, which drops all of its child entities too.
        # Looked up the way this Home Assistant asks for: async_get_device by
        # identifiers goes in 2027.8.
        device = device_by_identifier(
            self.hass, (const.DOMAIN, f"{self.id}_zone_{zone_id}")
        )
        if device is not None:
            dr.async_get(self.hass).async_remove_device(device.id)

    async def async_unload(self):
        """Remove all Smart Irrigation objects."""

        # Clear the in-memory zones dict only; the entity platform manages entity
        # state on unload. Registry entries are preserved so user customizations
        # (friendly names, areas) survive disable/re-enable cycles and entity_id
        # collisions (_2, _3 suffixes) no longer happen on re-enable. See #506.
        self.hass.data[const.DOMAIN]["zones"].clear()
        # The per-zone child sensors are guarded by "already created" in
        # sensor.py and keyed by zone id. The platform drops the entities on
        # unload, so a registry left populated made every reload skip them: the
        # six child sensors of each zone stayed unavailable until a restart,
        # while the duration sensor beside them came back (#845).
        self.hass.data[const.DOMAIN].pop("zone_child_sensors", None)
        # The per-zone binary sensors are guarded the same way, and stayed
        # unavailable after a reload for the same reason.
        self.hass.data[const.DOMAIN].pop("zone_binary_sensors", None)
        # Buttons and multiplier numbers have the same per-zone creation guard.
        # Only discard runtime objects; keep the HA entity registry untouched.
        self.hass.data[const.DOMAIN].pop("zone_buttons", None)
        self.hass.data[const.DOMAIN].pop("multiplier_numbers", None)
        self.hass.data[const.DOMAIN].pop("zone_valves", None)

        # remove subscriptions for coordinator
        while self._subscriptions:
            self._subscriptions.pop()()

        # cancel scheduled time trackers (midnight reset, auto calc/update/
        # clear, sunrise and irrigation start triggers): reloading the entry
        # creates a new coordinator, and these would keep firing on the old one.
        for attr in (
            "_track_midnight_time_unsub",
            "_track_auto_calc_time_unsub",
            "_track_auto_update_time_unsub",
            "_track_auto_update_delay_unsub",
            "_track_auto_clear_time_unsub",
            "_track_sunrise_event_unsub",
        ):
            if unsub := getattr(self, attr, None):
                unsub()
                setattr(self, attr, None)
        for unsub in self._track_irrigation_triggers_unsub:
            unsub()
        self._track_irrigation_triggers_unsub.clear()
        # and the recurring schedules' timers
        if manager := getattr(self, "recurring_schedule_manager", None):
            manager.async_unload()

        # cancel pending debounced sensor updates: they hold this coordinator
        # and would fire against it after the reload (#805).
        while self._debounced_update_cancel:
            _, cancel = self._debounced_update_cancel.popitem()
            cancel()
        # and a planned refresh of the live estimates (#1052)
        self.async_cancel_live_refresh()

        # stop watching linked valves (closed-loop bucket)
        self.async_teardown_observed_watering()

        # and the silent-sensor watch, with the notices it raised
        self.async_teardown_weather_liveness()

        # and the watch over the dry zones nothing waters
        self.async_teardown_zone_unwatered_watch()

        # cancel any in-flight direct valve runs
        cancelled_runs = self.async_teardown_valve_runs()

        # and the timers of the programs' schedules
        self.async_teardown_program_schedules()
        # and the starts waiting for their offset after another program (they
        # stay recorded, and the next start arms them again)
        self.async_teardown_chained_starts()

        # Wait for the cancelled runs to have shut their valves and put their
        # pumps off, so the setup that follows a reload cannot resume a run
        # (and switch the pump on) under their late cleanup.
        await self.async_wait_valve_runs(cancelled_runs)


@callback
def register_services(hass: HomeAssistant):
    """Register services used by Smart Irrigation integration."""

    coordinator = hass.data[const.DOMAIN]["coordinator"]

    # One action each where there were "one zone" and "all zones" pairs: a
    # target picks zones, no target means all (#1004). calculate supports an
    # optional response so `dry_run: true` can report what the calculation
    # would have done without writing anything.
    hass.services.async_register(
        const.DOMAIN,
        const.SERVICE_CALCULATE,
        coordinator.handle_calculate,
        supports_response=SupportsResponse.OPTIONAL,
    )
    hass.services.async_register(
        const.DOMAIN, const.SERVICE_UPDATE_WEATHER, coordinator.handle_update_weather
    )
    hass.services.async_register(
        const.DOMAIN, const.SERVICE_SET_BUCKET, coordinator.handle_set_bucket
    )
    hass.services.async_register(
        const.DOMAIN, const.SERVICE_SET_MULTIPLIER, coordinator.handle_set_multiplier
    )
    hass.services.async_register(
        const.DOMAIN,
        const.SERVICE_SET_SEASONAL_ADJUSTMENT,
        coordinator.handle_set_seasonal_adjustment,
    )

    # The old names, working as before until deprecated_actions.REMOVED_IN,
    # each call raising a repair issue that says what to use instead.
    old_handlers = {
        const.SERVICE_CALCULATE_ZONE: coordinator.handle_calculate_zone,
        const.SERVICE_CALCULATE_ALL_ZONES: coordinator.handle_calculate_all_zones,
        const.SERVICE_UPDATE_ZONE: coordinator.handle_update_zone,
        const.SERVICE_UPDATE_ALL_ZONES: coordinator.handle_update_all_zones,
        const.SERVICE_RESET_BUCKET: coordinator.handle_reset_bucket,
        const.SERVICE_RESET_ALL_BUCKETS: coordinator.handle_reset_all_buckets,
        const.SERVICE_SET_ALL_BUCKETS: coordinator.handle_set_all_buckets,
        const.SERVICE_SET_ALL_MULTIPLIERS: coordinator.handle_set_all_multipliers,
        const.SERVICE_CREATE_SEASONAL_ADJUSTMENT: (
            coordinator.handle_create_seasonal_adjustment
        ),
        const.SERVICE_UPDATE_SEASONAL_ADJUSTMENT: (
            coordinator.handle_update_seasonal_adjustment
        ),
        const.SERVICE_DELETE_SEASONAL_ADJUSTMENT: (
            coordinator.handle_delete_seasonal_adjustment
        ),
        const.SERVICE_CREATE_RECURRING_SCHEDULE: (
            coordinator.handle_create_recurring_schedule
        ),
        const.SERVICE_UPDATE_RECURRING_SCHEDULE: (
            coordinator.handle_update_recurring_schedule
        ),
        const.SERVICE_DELETE_RECURRING_SCHEDULE: (
            coordinator.handle_delete_recurring_schedule
        ),
    }
    with_response = (const.SERVICE_CALCULATE_ZONE, const.SERVICE_CALCULATE_ALL_ZONES)
    for action, handler in old_handlers.items():
        hass.services.async_register(
            const.DOMAIN,
            action,
            deprecated(hass, action, handler),
            supports_response=(
                SupportsResponse.OPTIONAL
                if action in with_response
                else SupportsResponse.NONE
            ),
        )

    hass.services.async_register(
        const.DOMAIN,
        const.SERVICE_CREDIT_WATERING,
        coordinator.handle_credit_watering,
    )

    hass.services.async_register(
        const.DOMAIN,
        const.SERVICE_RUN_PROGRAM,
        coordinator.handle_run_program,
        schema=RUN_PROGRAM_SCHEMA,
    )
    hass.services.async_register(
        const.DOMAIN, const.SERVICE_STOP_WATERING, coordinator.handle_stop_watering
    )
    hass.services.async_register(
        const.DOMAIN,
        const.SERVICE_STOP_PROGRAM,
        coordinator.handle_stop_program,
        schema=STOP_PROGRAM_SCHEMA,
    )
    hass.services.async_register(
        const.DOMAIN,
        const.SERVICE_SET_PROGRAM_ENABLED,
        # Switches every schedule of the program now that a program has no
        # on/off of its own; set_schedule_enabled replaces it.
        deprecated(
            hass,
            const.SERVICE_SET_PROGRAM_ENABLED,
            coordinator.handle_set_program_enabled,
        ),
        schema=SET_PROGRAM_ENABLED_SCHEMA,
    )
    hass.services.async_register(
        const.DOMAIN,
        const.SERVICE_SET_STEP_ENABLED,
        coordinator.handle_set_step_enabled,
        schema=SET_STEP_ENABLED_SCHEMA,
    )
    hass.services.async_register(
        const.DOMAIN,
        const.SERVICE_SET_SCHEDULE_ENABLED,
        coordinator.handle_set_schedule_enabled,
        schema=SET_SCHEDULE_ENABLED_SCHEMA,
    )
    hass.services.async_register(
        const.DOMAIN,
        const.SERVICE_SET_SCHEDULE,
        coordinator.handle_set_schedule,
        schema=SET_SCHEDULE_SCHEMA,
    )
    hass.services.async_register(
        const.DOMAIN,
        const.SERVICE_PAUSE_WATERING,
        coordinator.handle_pause_watering,
        schema=PAUSE_WATERING_SCHEMA,
    )
    hass.services.async_register(
        const.DOMAIN, const.SERVICE_RESUME_WATERING, coordinator.handle_resume_watering
    )
    hass.services.async_register(
        const.DOMAIN,
        const.SERVICE_NEXT_STEP,
        coordinator.handle_next_step,
        schema=NEXT_STEP_SCHEMA,
    )
    hass.services.async_register(
        const.DOMAIN,
        const.SERVICE_SUSPEND,
        coordinator.handle_suspend,
        schema=SUSPEND_SCHEMA,
    )
    hass.services.async_register(
        const.DOMAIN,
        const.SERVICE_ADJUST_PROGRAM,
        coordinator.handle_adjust_program,
        schema=ADJUST_PROGRAM_SCHEMA,
    )
    hass.services.async_register(
        const.DOMAIN,
        const.SERVICE_WATER_ZONE,
        coordinator.handle_water_zone,
        schema=WATER_ZONE_SCHEMA,
    )
    hass.services.async_register(
        const.DOMAIN,
        const.SERVICE_USE_MEASURED_THROUGHPUT,
        coordinator.handle_use_measured_throughput,
    )

    hass.services.async_register(
        const.DOMAIN,
        const.SERVICE_POSTPONE_IRRIGATION,
        coordinator.handle_postpone_irrigation,
    )
    hass.services.async_register(
        const.DOMAIN,
        const.SERVICE_RESUME_IRRIGATION,
        coordinator.handle_resume_irrigation,
    )

    hass.services.async_register(
        const.DOMAIN,
        const.SERVICE_CLEAR_WEATHERDATA,
        coordinator.handle_clear_weatherdata,
    )

    hass.services.async_register(
        const.DOMAIN, const.SERVICE_SET_ZONE, coordinator.handle_set_zone
    )

    hass.services.async_register(
        const.DOMAIN,
        const.SERVICE_GENERATE_WATERING_CALENDAR,
        coordinator.handle_generate_watering_calendar,
    )
