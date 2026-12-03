from __future__ import annotations

import voluptuous as vol
from homeassistant.components.esphome import DOMAIN as ESPHOME_DOMAIN
from homeassistant.components.intent.const import TIMER_DATA
from homeassistant.components.intent.timers import TimerManager, TimerNotFoundError
from homeassistant.core import HomeAssistant, ServiceCall, ServiceResponse, SupportsResponse
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import (
    config_validation as cv,
    device_registry as dr,
    entity_registry as er,
)

from .const import DOMAIN, MANUFACTURERS

TIMER_LIST = "timer_list"
LISTED = ["active", "paused"]

START_SCHEMA = vol.Schema(
    {
        vol.Required("node"): cv.string,
        vol.Required("duration"): vol.All(cv.time_period, cv.positive_timedelta),
        vol.Optional("name"): cv.string,
    }
)
ID_SCHEMA = vol.Schema({vol.Required("timer_id"): cv.string})
LIST_SCHEMA = vol.Schema({vol.Required("node"): cv.string})


def _manager(hass: HomeAssistant) -> TimerManager | None:
    return hass.data.get(TIMER_DATA)


def _devices(hass: HomeAssistant, node: str | None = None) -> list[str]:
    wanted = node.replace("-", "_") if node is not None else None
    registry = dr.async_get(hass)
    found = []
    for entry in hass.config_entries.async_entries(ESPHOME_DOMAIN):
        info = getattr(getattr(entry, "runtime_data", None), "device_info", None)
        if info is None or info.manufacturer not in MANUFACTURERS:
            continue
        if wanted is not None and info.name.replace("-", "_") != wanted:
            continue
        found.extend(d.id for d in dr.async_entries_for_config_entry(registry, entry.entry_id))
    return found


def _timer_list(hass: HomeAssistant, device_id: str) -> str | None:
    for entry in er.async_entries_for_device(er.async_get(hass), device_id):
        if entry.domain == TIMER_LIST and not entry.disabled_by:
            return entry.entity_id
    return None


def _device(hass: HomeAssistant, node: str) -> tuple[str, str | None]:
    manager = _manager(hass)
    for device in _devices(hass, node):
        if entity := _timer_list(hass, device):
            return device, entity
        if manager is not None and manager.is_timer_device(device):
            return device, None
    raise ServiceValidationError(f"{node} is not an EchoLocal or LANovo device with voice timers")


async def _listed(hass: HomeAssistant, entity: str) -> list[dict]:
    response = await hass.services.async_call(
        TIMER_LIST,
        "get_timers",
        {"entity_id": entity, "status": LISTED},
        blocking=True,
        return_response=True,
    )
    return response[entity]["timers"]


async def _holder(hass: HomeAssistant, timer_id: str) -> str | None:
    for device in _devices(hass):
        entity = _timer_list(hass, device)
        if entity and any(t["timer_id"] == timer_id for t in await _listed(hass, entity)):
            return entity
    return None


def async_setup(hass: HomeAssistant) -> None:
    async def timer_start(call: ServiceCall) -> ServiceResponse:
        device, entity = _device(hass, call.data["node"])
        if entity is not None:
            data = {"entity_id": entity, "duration": call.data["duration"]}
            if name := call.data.get("name"):
                data["name"] = name
            response = await hass.services.async_call(
                TIMER_LIST, "create_timer", data, blocking=True, return_response=True
            )
            return {"timer_id": response[entity]["timer_id"]}
        hours, rest = divmod(int(call.data["duration"].total_seconds()), 3600)
        minutes, seconds = divmod(rest, 60)
        timer_id = _manager(hass).start_timer(
            device,
            hours or None,
            minutes or None,
            seconds or None,
            language=hass.config.language,
            name=call.data.get("name"),
        )
        return {"timer_id": timer_id}

    async def timer_list(call: ServiceCall) -> ServiceResponse:
        device, entity = _device(hass, call.data["node"])
        if entity is not None:
            held = sorted(await _listed(hass, entity), key=lambda t: t["created_at"])
            return {
                "timers": [
                    {
                        "timer_id": t["timer_id"],
                        "name": t["name"] or "",
                        "total": round(t["total_duration"]),
                        "left": round(t["remaining"]),
                        "paused": t["status"] == "paused",
                    }
                    for t in held
                ]
            }
        held = sorted(
            (t for t in _manager(hass).timers.values() if t.device_id == device),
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
            timer_id = call.data["timer_id"]
            if entity := await _holder(hass, timer_id):
                await hass.services.async_call(
                    TIMER_LIST,
                    operation,
                    {"entity_id": entity, "timer_id": timer_id},
                    blocking=True,
                )
                return
            manager = _manager(hass)
            if manager is None:
                raise ServiceValidationError(f"No voice timer {timer_id}")
            try:
                if act := getattr(manager, f"async_{operation}", None):
                    await act(timer_id)
                else:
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
