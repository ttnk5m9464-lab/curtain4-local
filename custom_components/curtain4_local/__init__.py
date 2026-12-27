"""Local integration with shared controller and explicit-speed action."""
import voluptuous as vol
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform, ATTR_ENTITY_ID
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import service
from .const import DOMAIN
from .controller import Controller
from .driver import SPEEDS

async def _move_service(entity, call):
    # Reject multi-target, area/device or implicit all to avoid contradictory
    # pair / individual commands in one Home Assistant service call.
    target=call.data.get(ATTR_ENTITY_ID)
    if isinstance(target,str):
        target=[target]
    if target!=[entity.entity_id] or any(call.data.get(k) for k in ("device_id","area_id","floor_id","label_id")):
        raise HomeAssistantError("Select exactly one Curtain 4 Local cover entity")
    await entity.async_move_with_speed(call.data["position"],call.data["speed"])

async def async_setup(hass:HomeAssistant,config:dict)->bool:
    # HA's native entity-service handler applies entity permissions.
    service.async_register_platform_entity_service(hass,DOMAIN,"move",
        entity_domain="cover",func=_move_service,
        schema={vol.Required("position"):vol.All(int,vol.Range(min=0,max=100)),
                vol.Required("speed"):vol.In(list(SPEEDS))})
    return True

async def async_setup_entry(hass:HomeAssistant,entry:ConfigEntry)->bool:
    controller=Controller(hass,entry)
    entry.runtime_data=controller
    try:
        controller.start()
        await hass.config_entries.async_forward_entry_setups(entry,[Platform.COVER,Platform.SELECT])
    except BaseException:
        await controller.close()
        raise
    return True

async def async_unload_entry(hass:HomeAssistant,entry:ConfigEntry)->bool:
    if not await hass.config_entries.async_unload_platforms(entry,[Platform.COVER,Platform.SELECT]):
        return False
    await entry.runtime_data.close()
    return True
