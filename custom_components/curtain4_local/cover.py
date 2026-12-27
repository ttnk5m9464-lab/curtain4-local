"""Cover views for group, primary and secondary using one controller."""
from homeassistant.components.cover import ATTR_POSITION,CoverDeviceClass,CoverEntity,CoverEntityFeature
from homeassistant.core import callback
from homeassistant.helpers.device_registry import DeviceInfo
from .const import DOMAIN

ROLE_NAMES={"both":"Beide","master":"Motor A","secondary":"Motor B"}

async def async_setup_entry(hass, config_entry, async_add_entities):
    controller=config_entry.runtime_data
    async_add_entities([CurtainCover(controller,role) for role in controller.roles])

def device_info(controller):
    key=controller.address.replace(":","").lower()
    return DeviceInfo(identifiers={(DOMAIN,key)},manufacturer="SwitchBot",
          model="Curtain Track 4 pair" if controller.slave else "Curtain Track 4",name=controller.entry.title)

class CurtainCover(CoverEntity):
    _attr_device_class=CoverDeviceClass.CURTAIN
    _attr_should_poll=False
    _attr_supported_features=(CoverEntityFeature.OPEN|CoverEntityFeature.CLOSE|
        CoverEntityFeature.STOP|CoverEntityFeature.SET_POSITION)
    _attr_available=False
    _attr_current_cover_position=None
    _attr_is_closed=None

    def __init__(self,controller,role):
        self.controller=controller
        self.role=role
        key=controller.address.replace(":","").lower()
        # preserve the original entry's unique ID for combined or standalone view
        self._attr_unique_id=key if role=="both" or not controller.slave else f"{key}_{role}"
        self._attr_name=controller.entry.title if not controller.slave or role=="both" else f"{controller.entry.title} {ROLE_NAMES[role]}"
        self._attr_device_info=device_info(controller)

    async def async_added_to_hass(self):
        await super().async_added_to_hass()
        self.async_on_remove(self.controller.subscribe(self._update))
        self._update()

    @callback
    def _update(self):
        c=self.controller
        self._attr_available=c.available
        p=c.position(self.role)
        self._attr_current_cover_position=p
        if p is None:
            self._attr_is_closed=None
            self._attr_extra_state_attributes={}
        else:
            self._attr_is_closed=(c.master_state.position==0 and c.slave_state.position==0) if self.role=="both" else p==0
            attrs={"motion_speed":c.speeds[self.role],"motor_role":self.role}
            if c.slave:
                a,b=c.master_state.position,c.slave_state.position
                attrs.update(master_position=a,secondary_position=b,position_difference=abs(a-b))
            self._attr_extra_state_attributes=attrs
        self.async_write_ha_state()

    async def async_open_cover(self,**kwargs):
        await self.controller.move(self.role,100)

    async def async_close_cover(self,**kwargs):
        await self.controller.move(self.role,0)

    async def async_set_cover_position(self,**kwargs):
        await self.controller.move(self.role,kwargs[ATTR_POSITION])

    async def async_move_with_speed(self,position,speed):
        await self.controller.move(self.role,position,speed)

    async def async_stop_cover(self,**kwargs):
        await self.controller.stop(self.role)
