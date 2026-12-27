"""Shared connection, actual position and speed settings for all pair views."""
from __future__ import annotations

import asyncio
from homeassistant.components import bluetooth
from homeassistant.const import CONF_ADDRESS
from homeassistant.core import callback
from homeassistant.exceptions import HomeAssistantError
from .const import CONF_KEY_ID, CONF_KEY, CONF_SLAVE_ADDRESS
from .driver import CurtainDriver, SPEEDS, parse_state

class Controller:
    def __init__(self,hass,entry):
        self.hass=hass
        self.entry=entry
        self.address=entry.data[CONF_ADDRESS]
        self.slave=entry.data.get(CONF_SLAVE_ADDRESS)
        self.roles=("both","master","secondary") if self.slave else ("master",)
        self.speeds={role:"default" for role in self.roles}
        self.master_state=None
        self.slave_state=None
        self.master_present=False
        self.slave_present=False
        self.driver=None
        self._listeners=[]
        self._unsubs=[]
        self._lock=asyncio.Lock()

    @callback
    def subscribe(self,listener):
        self._listeners.append(listener)
        return lambda: self._listeners.remove(listener)

    @callback
    def notify(self):
        for listener in list(self._listeners):
            listener()

    @callback
    def start(self):
        for address,connectable in [(self.address,True)]+([(self.slave,False)] if self.slave else []):
            self._unsubs.append(bluetooth.async_register_callback(self.hass,self.advertisement,
                {"address":address,"connectable":connectable},bluetooth.BluetoothScanningMode.ACTIVE))
            self._unsubs.append(bluetooth.async_track_unavailable(self.hass,self.unavailable,address,connectable))
            info=bluetooth.async_last_service_info(self.hass,address,connectable=connectable)
            if info is not None:
                self.advertisement(info,None)

    async def close(self):
        for unsubscribe in self._unsubs:
            unsubscribe()
        self._unsubs.clear()
        async with self._lock:
            if self.driver:
                await self.driver.close_connection()
                self.driver=None

    @callback
    def advertisement(self,info,change):
        address=info.address.upper()
        if address!=self.address.upper() and (not self.slave or address!=self.slave.upper()):
            return
        state=parse_state(info.service_data,info.manufacturer_data,known_device=True)
        if state is None:
            self.unavailable(info)
            return
        if address==self.address.upper():
            self.master_state=state
            self.master_present=True
        else:
            self.slave_state=state
            self.slave_present=True
        self.notify()

    @callback
    def unavailable(self,info):
        if info is None or info.address.upper()==self.address.upper():
            self.master_present=False
        elif self.slave and info.address.upper()==self.slave.upper():
            self.slave_present=False
        self.notify()

    def master_valid(self):
        s=self.master_state
        if not self.master_present or s is None or not s.calibrated:
            return False
        return s.chain_length==2 and s.group_master if self.slave else s.chain_length<=1

    def slave_valid(self):
        s=self.slave_state
        return bool(self.slave_present and s and s.calibrated and s.chain_length in (1, 2) and not s.group_master)

    @property
    def available(self):
        return self.master_valid() and (not self.slave or self.slave_valid())

    def position(self,role):
        if not self.available or role not in self.roles:
            return None
        p=self.master_state.position
        if role=="master": return p
        q=self.slave_state.position
        if role=="secondary": return q
        return round((p+q)/2)

    @callback
    def set_speed(self,role,speed):
        if role not in self.roles or speed not in SPEEDS:
            raise HomeAssistantError("Unknown motor or speed")
        self.speeds[role]=speed
        self.notify()

    def _driver(self,*,stop=False):
        if not self.master_valid() or (not stop and not self.available):
            raise HomeAssistantError("Motor or linked pair not confirmed; use SwitchBot app")
        device=bluetooth.async_ble_device_from_address(self.hass,self.address,connectable=True)
        if device is None:
            raise HomeAssistantError("No connectable Bluetooth proxy in range")
        if self.driver is None:
            self.driver=CurtainDriver(device,self.entry.data[CONF_KEY_ID],self.entry.data[CONF_KEY])
        else:
            self.driver.update_ble_device(device)
        return self.driver

    async def move(self,role,position,speed=None):
        if role not in self.roles:
            raise HomeAssistantError("Unknown motor")
        chosen=self.speeds[role] if speed is None else speed
        if chosen not in SPEEDS:
            raise HomeAssistantError("Unknown speed")
        # A single controller serializes all three cover entities' commands.
        async with self._lock:
            driver=self._driver()
            try:
                if self.slave:
                    await driver.send_position(position,master_address=self.address,
                        slave_address=self.slave,role=role,speed=chosen)
                else:
                    await driver.send_position(position,role=role,speed=chosen)
            except Exception:
                raise HomeAssistantError("Curtain 4 command not confirmed; check Bluetooth and actual position") from None

    async def stop(self,role):
        if role not in self.roles:
            raise HomeAssistantError("Unknown motor")
        async with self._lock:
            driver=self._driver(stop=True)
            try:
                await driver.stop(paired=bool(self.slave),role=role)
            except Exception:
                raise HomeAssistantError("Curtain 4 stop not confirmed; use SwitchBot app if needed") from None
