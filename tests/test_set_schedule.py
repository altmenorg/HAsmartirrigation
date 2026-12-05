"""set_schedule changes when a schedule starts, from a dashboard (#1089).

A program's schedule could only be changed in the panel: neighbours sharing
one Home Assistant, each with a program of their own, could no longer set
their own watering time from a dashboard. The action changes the start of one
schedule, a clock time or a sun event and its offset, and keeps the rest.
"""

import pytest
import voluptuous as vol
from homeassistant.exceptions import ServiceValidationError

from custom_components.smart_irrigation import const
from custom_components.smart_irrigation.service_handlers import clock_time
from custom_components.smart_irrigation.watering_control import SET_SCHEDULE_SCHEMA
from tests.test_manual_runs import _call, _handlers
from tests.test_program_runner import _program
from tests.test_watering_control import _silence_dispatcher  # noqa: F401


def _programs():
    return [
        _program(
            schedules=[
                {
                    "id": "morning",
                    "time": "06:00",
                    "weekdays": [0, 2, 4],
                    "weather": False,
                }
            ]
        )
    ]


def _schedule(handlers):
    [program] = handlers.store.config.programs
    [schedule] = program[const.PROGRAM_SCHEDULES]
    return schedule


async def test_a_new_time_is_stored_and_the_schedules_armed_again(monkeypatch):
    _, handlers = _handlers(monkeypatch, _programs())

    await handlers.handle_set_schedule(
        _call(program_id="evening", schedule_id="morning", time="07:15:00")
    )

    schedule = _schedule(handlers)
    assert schedule[const.SCHEDULE_TYPE] == "time"
    assert schedule[const.SCHEDULE_TIME] == "07:15"
    # The rest of the schedule is kept.
    assert schedule[const.SCHEDULE_WEEKDAYS] == [0, 2, 4]
    assert schedule[const.SCHEDULE_WEATHER] is False
    assert handlers.rearmed == 1


async def test_a_sun_event_and_its_offset_make_it_follow_the_sun(monkeypatch):
    _, handlers = _handlers(monkeypatch, _programs())

    await handlers.handle_set_schedule(
        _call(
            program_id="evening",
            schedule_id="morning",
            event="sunset",
            offset_minutes=-30,
        )
    )

    schedule = _schedule(handlers)
    assert schedule[const.SCHEDULE_TYPE] == "sun"
    assert schedule[const.SCHEDULE_EVENT] == "sunset"
    assert schedule[const.SCHEDULE_OFFSET_MINUTES] == -30


async def test_an_offset_alone_keeps_the_event(monkeypatch):
    _, handlers = _handlers(monkeypatch, _programs())
    await handlers.handle_set_schedule(
        _call(program_id="evening", schedule_id="morning", event="sunrise")
    )

    await handlers.handle_set_schedule(
        _call(program_id="evening", schedule_id="morning", offset_minutes=45)
    )

    schedule = _schedule(handlers)
    assert schedule[const.SCHEDULE_EVENT] == "sunrise"
    assert schedule[const.SCHEDULE_OFFSET_MINUTES] == 45


async def test_the_same_time_again_changes_nothing(monkeypatch):
    _, handlers = _handlers(monkeypatch, _programs())

    await handlers.handle_set_schedule(
        _call(program_id="evening", schedule_id="morning", time="06:00")
    )

    assert handlers.rearmed == 0


@pytest.mark.parametrize(
    "data",
    [
        {"time": "07:00", "event": "sunrise"},
        {},
        {"time": "25:00"},
        {"time": "noon"},
    ],
)
async def test_a_call_that_cannot_be_meant_is_refused(monkeypatch, data):
    _, handlers = _handlers(monkeypatch, _programs())

    with pytest.raises(ServiceValidationError):
        await handlers.handle_set_schedule(
            _call(program_id="evening", schedule_id="morning", **data)
        )
    assert handlers.rearmed == 0


async def test_an_unknown_schedule_is_refused(monkeypatch):
    _, handlers = _handlers(monkeypatch, _programs())

    with pytest.raises(ServiceValidationError):
        await handlers.handle_set_schedule(
            _call(program_id="evening", schedule_id="nope", time="07:00")
        )


async def test_nothing_changes_when_the_controller_is_off(monkeypatch):
    _, handlers = _handlers(monkeypatch, _programs())
    handlers.store.config.full_controller = False

    await handlers.handle_set_schedule(
        _call(program_id="evening", schedule_id="morning", time="07:00")
    )

    assert handlers.rearmed == 0


def test_the_schema():
    assert SET_SCHEDULE_SCHEMA(
        {"program_id": "a", "schedule_id": "b", "event": "sunset", "offset_minutes": 10}
    )
    with pytest.raises(vol.Invalid):
        SET_SCHEDULE_SCHEMA({"program_id": "a", "schedule_id": "b", "event": "noon"})
    with pytest.raises(vol.Invalid):
        SET_SCHEDULE_SCHEMA(
            {"program_id": "a", "schedule_id": "b", "offset_minutes": 900}
        )


def test_a_time_of_day():
    assert clock_time("7:05") == "07:05"
    assert clock_time("21:30:00") == "21:30"
    with pytest.raises(ServiceValidationError):
        clock_time("21:60")
