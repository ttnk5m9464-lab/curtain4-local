"""Local per-target speed settings on HA 2025, no device settings writes."""
from homeassistant.components.select import SelectEntity
from homeassistant.helpers.restore_state import RestoreEntity
from homeassistant.core import callback
from .driver import SPEEDS
from .cover import ROLE_NAMES,device_info

async def async_setup_entry(hass,config_entry,async_add_entities):
    controller=config_entry.runtime_data
    async_add_entities([CurtainSpeed(controller,role) for role in controller.roles])

class CurtainSpeed(SelectEntity,RestoreEntity):
    _attr_should_poll=False
    _attr_options=list(SPEEDS)
    _attr_current_option="default"

    def __init__(self,controller,role):
        self.controller=controller
        self.role=role
        key=controller.address.replace(":","").lower()
        self._attr_unique_id=f"{key}_{role}_speed"
        self._attr_name=f"{controller.entry.title} {ROLE_NAMES[role]} snelheid" if controller.slave else f"{controller.entry.title} snelheid"
        self._attr_device_info=device_info(controller)

    async def async_added_to_hass(self):
        await super().async_added_to_hass()
        last=await self.async_get_last_state()
        if last and last.state in SPEEDS:
            self.controller.set_speed(self.role,last.state)
        self.async_on_remove(self.controller.subscribe(self._update))
        self._update()

    @callback
    def _update(self):
        self._attr_current_option=self.controller.speeds[self.role]
        self.async_write_ha_state()

    async def async_select_option(self,option):
        self.controller.set_speed(self.role,option)
