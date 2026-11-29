from types import SimpleNamespace

import pytest
from homeassistant.components.intent.timers import (
    TimerEventType,
    TimerInfo,
    async_register_timer_handler,
)
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import device_registry as dr
from homeassistant.setup import async_setup_component
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.echolocal import timers
from custom_components.echolocal.const import DOMAIN


def device(hass: HomeAssistant, name: str, manufacturer: str = "LANovo") -> str:
    entry = MockConfigEntry(domain="esphome", data={"device_name": name}, title=name)
    entry.add_to_hass(hass)
    entry.runtime_data = SimpleNamespace(
        device_info=SimpleNamespace(name=name, manufacturer=manufacturer)
    )
    return (
        dr.async_get(hass)
        .async_get_or_create(config_entry_id=entry.entry_id, identifiers={("esphome", name)})
        .id
    )


@pytest.fixture
async def heard(hass: HomeAssistant) -> list[tuple[TimerEventType, TimerInfo]]:
    assert await async_setup_component(hass, "intent", {})
    timers.async_setup(hass)
    events: list[tuple[TimerEventType, TimerInfo]] = []
    kitchen = device(hass, "kitchen-display")
    async_register_timer_handler(hass, kitchen, lambda kind, t: events.append((kind, t)))
    return events


async def start(hass: HomeAssistant, **data) -> str:
    response = await hass.services.async_call(
        DOMAIN, "timer_start", data, blocking=True, return_response=True
    )
    return response["timer_id"]


async def act(hass: HomeAssistant, operation: str, timer_id: str) -> None:
    await hass.services.async_call(
        DOMAIN, f"timer_{operation}", {"timer_id": timer_id}, blocking=True
    )


async def test_a_started_timer_reaches_the_device_as_a_voice_timer(hass: HomeAssistant, heard):
    timer_id = await start(hass, node="kitchen_display", duration={"minutes": 90}, name="Roast")
    [(kind, timer)] = heard
    assert kind == TimerEventType.STARTED
    assert timer.id == timer_id
    assert timer.name == "Roast"
    assert timer.seconds == 5400
    assert (timer.start_hours, timer.start_minutes, timer.start_seconds) == (1, 30, None)


async def test_pause_resume_and_cancel_reach_the_device(hass: HomeAssistant, heard):
    timer_id = await start(hass, node="kitchen-display", duration="00:05:00")
    await act(hass, "pause", timer_id)
    assert heard[-1][1].is_active is False
    await act(hass, "resume", timer_id)
    assert heard[-1][1].is_active is True
    await act(hass, "cancel", timer_id)
    assert [kind for kind, _ in heard] == [
        TimerEventType.STARTED,
        TimerEventType.UPDATED,
        TimerEventType.UPDATED,
        TimerEventType.CANCELLED,
    ]


async def test_a_device_lists_only_its_own_timers_oldest_first(hass: HomeAssistant, heard):
    porch = device(hass, "porch")
    async_register_timer_handler(hass, porch, lambda kind, t: None)
    pasta = await start(hass, node="kitchen_display", duration={"minutes": 10}, name="Pasta")
    await start(hass, node="porch", duration={"minutes": 3})
    oven = await start(hass, node="kitchen_display", duration={"minutes": 45})
    await act(hass, "pause", pasta)

    listed = await hass.services.async_call(
        DOMAIN, "timers", {"node": "kitchen-display"}, blocking=True, return_response=True
    )
    first, second = listed["timers"]
    assert first == {"timer_id": pasta, "name": "Pasta", "total": 600, "left": 600, "paused": True}
    assert 2690 <= second.pop("left") <= 2700
    assert second == {"timer_id": oven, "name": "", "total": 2700, "paused": False}


async def test_an_unknown_timer_is_refused(hass: HomeAssistant, heard):
    with pytest.raises(ServiceValidationError, match="No voice timer gone"):
        await act(hass, "cancel", "gone")


async def test_a_device_that_is_not_ours_cannot_start_one(hass: HomeAssistant, heard):
    other = device(hass, "porch", manufacturer="Espressif")
    async_register_timer_handler(hass, other, lambda kind, t: None)
    with pytest.raises(ServiceValidationError, match="porch"):
        await start(hass, node="porch", duration={"seconds": 30})


async def test_a_device_without_voice_timers_cannot_start_one(hass: HomeAssistant, heard):
    device(hass, "hallway")
    with pytest.raises(ServiceValidationError, match="hallway"):
        await start(hass, node="hallway", duration={"seconds": 30})
