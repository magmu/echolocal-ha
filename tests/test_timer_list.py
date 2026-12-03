import pytest
from homeassistant.components.timer_list.const import DATA_COMPONENT, TimerStatus
from homeassistant.components.timer_list.in_memory import InMemoryTimerListEntity
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import entity_registry as er
from homeassistant.setup import async_setup_component

from custom_components.echolocal import timers
from custom_components.echolocal.const import DOMAIN

from .test_timers import act, device, start


async def timer_list(hass: HomeAssistant, name: str) -> InMemoryTimerListEntity:
    unique = f"{name}-timer_list"
    registry = er.async_get(hass)
    entry = registry.async_get_or_create(
        "timer_list", "timer_list", unique, suggested_object_id=f"{name}_timers"
    )
    entity = InMemoryTimerListEntity()
    entity._attr_unique_id = unique
    await hass.data[DATA_COMPONENT].async_add_entities([entity])
    registry.async_update_entity(entry.entity_id, device_id=device(hass, name))
    return entity


@pytest.fixture
async def kitchen(hass: HomeAssistant):
    assert await async_setup_component(hass, "timer_list", {})
    timers.async_setup(hass)
    yield await timer_list(hass, "kitchen-display")
    for entity in hass.data[DATA_COMPONENT].entities:
        for timer in entity.timers:
            if timer.status in (TimerStatus.ACTIVE, TimerStatus.PAUSED):
                await entity.async_cancel_timer(timer.timer_id)


async def listed(hass: HomeAssistant, node: str) -> list[dict]:
    response = await hass.services.async_call(
        DOMAIN, "timers", {"node": node}, blocking=True, return_response=True
    )
    return response["timers"]


async def test_a_started_timer_lands_in_the_device_timer_list(hass: HomeAssistant, kitchen):
    timer_id = await start(hass, node="kitchen_display", duration={"minutes": 90}, name="Roast")
    [timer] = kitchen.timers
    assert timer.timer_id == timer_id
    assert timer.name == "Roast"
    assert timer.created_duration.total_seconds() == 5400
    assert timer.status == TimerStatus.ACTIVE


async def test_pause_resume_and_cancel_drive_the_timer_list(hass: HomeAssistant, kitchen):
    timer_id = await start(hass, node="kitchen-display", duration="00:05:00")
    await act(hass, "pause", timer_id)
    assert kitchen.timers[0].status == TimerStatus.PAUSED
    await act(hass, "resume", timer_id)
    assert kitchen.timers[0].status == TimerStatus.ACTIVE
    await act(hass, "cancel", timer_id)
    assert await listed(hass, "kitchen-display") == []


async def test_a_timer_list_lists_only_its_own_timers_oldest_first(hass: HomeAssistant, kitchen):
    await timer_list(hass, "porch")
    pasta = await start(hass, node="kitchen_display", duration={"minutes": 10}, name="Pasta")
    await start(hass, node="porch", duration={"minutes": 3})
    oven = await start(hass, node="kitchen_display", duration={"minutes": 45})
    await act(hass, "pause", pasta)

    first, second = await listed(hass, "kitchen-display")
    assert first == {"timer_id": pasta, "name": "Pasta", "total": 600, "left": 600, "paused": True}
    assert 2690 <= second.pop("left") <= 2700
    assert second == {"timer_id": oven, "name": "", "total": 2700, "paused": False}


async def test_an_unknown_timer_is_refused_with_timer_lists(hass: HomeAssistant, kitchen):
    with pytest.raises(ServiceValidationError, match="No voice timer gone"):
        await act(hass, "pause", "gone")
