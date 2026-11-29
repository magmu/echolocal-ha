from __future__ import annotations

import voluptuous as vol
from homeassistant.components.esphome import DOMAIN as ESPHOME_DOMAIN
from homeassistant.components.intent.const import TIMER_DATA
from homeassistant.components.intent.timers import TimerManager, TimerNotFoundError
from homeassistant.core import HomeAssistant, ServiceCall, ServiceResponse, SupportsResponse
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import config_validation as cv, device_registry as dr

from .const import DOMAIN, MANUFACTURERS

START_SCHEMA = vol.Schema(
    {
        vol.Required("node"): cv.string,
        vol.Required("duration"): vol.All(cv.time_period, cv.positive_timedelta),
        vol.Optional("name"): cv.string,
    }
)
ID_SCHEMA = vol.Schema({vol.Required("timer_id"): cv.string})
LIST_SCHEMA = vol.Schema({vol.Required("node"): cv.string})


def _manager(hass: HomeAssistant) -> TimerManager:
    manager: TimerManager | None = hass.data.get(TIMER_DATA)
    if manager is None:
        raise ServiceValidationError("Voice timers are not set up")
    return manager


def _device(hass: HomeAssistant, manager: TimerManager, node: str) -> str:
    wanted = node.replace("-", "_")
    registry = dr.async_get(hass)
    for entry in hass.config_entries.async_entries(ESPHOME_DOMAIN):
        info = getattr(getattr(entry, "runtime_data", None), "device_info", None)
        if (
            info is None
            or info.manufacturer not in MANUFACTURERS
            or info.name.replace("-", "_") != wanted
        ):
            continue
        for device in dr.async_entries_for_config_entry(registry, entry.entry_id):
            if manager.is_timer_device(device.id):
                return device.id
    raise ServiceValidationError(f"{node} is not an EchoLocal or LANovo device with voice timers")


def async_setup(hass: HomeAssistant) -> None:
    async def timer_start(call: ServiceCall) -> ServiceResponse:
        manager = _manager(hass)
        device = _device(hass, manager, call.data["node"])
        hours, rest = divmod(int(call.data["duration"].total_seconds()), 3600)
        minutes, seconds = divmod(rest, 60)
        timer_id = manager.start_timer(
            device,
            hours or None,
            minutes or None,
            seconds or None,
            language=hass.config.language,
            name=call.data.get("name"),
        )
        return {"timer_id": timer_id}

    async def timer_list(call: ServiceCall) -> ServiceResponse:
        manager = _manager(hass)
        device = _device(hass, manager, call.data["node"])
        held = sorted(
            (t for t in manager.timers.values() if t.device_id == device),
            key=lambda t: t.created_at,
        )
        return {
            "timers": [
                {
                    "timer_id": t.id,
                    "name": t.name or "",
                    "total": t.seconds,
                    "left": t.seconds_left,
                    "paused": not t.is_active,
                }
                for t in held
            ]
        }

    def change(operation: str):
        async def handle(call: ServiceCall) -> None:
            manager = _manager(hass)
            timer_id = call.data["timer_id"]
            try:
                getattr(manager, operation)(timer_id)
            except TimerNotFoundError as err:
                raise ServiceValidationError(f"No voice timer {timer_id}") from err

        return handle

    hass.services.async_register(
        DOMAIN,
        "timer_start",
        timer_start,
        schema=START_SCHEMA,
        supports_response=SupportsResponse.OPTIONAL,
    )
    hass.services.async_register(
        DOMAIN,
        "timers",
        timer_list,
        schema=LIST_SCHEMA,
        supports_response=SupportsResponse.ONLY,
    )
    hass.services.async_register(DOMAIN, "timer_pause", change("pause_timer"), schema=ID_SCHEMA)
    hass.services.async_register(DOMAIN, "timer_resume", change("unpause_timer"), schema=ID_SCHEMA)
    hass.services.async_register(DOMAIN, "timer_cancel", change("cancel_timer"), schema=ID_SCHEMA)
