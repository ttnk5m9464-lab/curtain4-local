"""Local config flow, with explicit single-motor or existing two-motor enrollment."""
from __future__ import annotations

import logging

import voluptuous as vol
from homeassistant.components import bluetooth
from homeassistant.config_entries import ConfigFlow
from homeassistant.const import CONF_ADDRESS, CONF_NAME, CONF_USERNAME, CONF_PASSWORD
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.selector import TextSelector, TextSelectorConfig, TextSelectorType

from .const import DOMAIN, CONF_KEY, CONF_KEY_ID, CONF_SLAVE_ADDRESS
from .driver import CurtainDriver, parse_state
from .account import fetch_key
from .vendor.crypto import check_key

_LOGGER = logging.getLogger(__name__)

PASSWORD = TextSelector(TextSelectorConfig(type=TextSelectorType.PASSWORD))

class CurtainConfigFlow(ConfigFlow, domain=DOMAIN):
    VERSION = 1

    def __init__(self):
        self._address = None
        self._name = None

    async def async_step_user(self, user_input=None):
        candidates = {}
        grouped = False
        for info in bluetooth.async_discovered_service_info(self.hass, connectable=True):
            state = parse_state(info.service_data, info.manufacturer_data)
            if state is None:
                continue
            if state.chain_length > 1 and not (state.chain_length == 2 and state.group_master):
                grouped = True
                continue
            if not state.calibrated:
                continue
            name = "Curtain 4 dubbelgordijn (hoofdmotor)" if state.chain_length == 2 else "Curtain 4"
            candidates[info.address] = f"{name} ({info.address})"
        if not candidates:
            return self.async_abort(reason="grouped" if grouped else "not_found")
        if user_input is not None and user_input[CONF_ADDRESS] in candidates:
            self._address = user_input[CONF_ADDRESS]
            self._name = user_input.get(CONF_NAME) or candidates[self._address]
            await self.async_set_unique_id(self._address.replace(":","").lower())
            self._abort_if_unique_id_configured()
            return await self.async_step_method()
        return self.async_show_form(step_id="user", data_schema=vol.Schema({
            vol.Required(CONF_ADDRESS): vol.In(candidates),
            vol.Optional(CONF_NAME): str,
        }))

    async def async_step_method(self, user_input=None):
        return self.async_show_menu(step_id="method", menu_options=["key","account"])

    async def async_step_key(self, user_input=None):
        errors = {}
        if user_input is not None:
            result = await self._finish(user_input[CONF_KEY_ID], user_input[CONF_KEY])
            if not isinstance(result, str):
                return result
            errors["base"] = result
        return self.async_show_form(step_id="key", errors=errors,
            data_schema=vol.Schema({vol.Required(CONF_KEY_ID): PASSWORD, vol.Required(CONF_KEY): PASSWORD}))

    async def async_step_account(self, user_input=None):
        errors = {}
        if user_input is not None:
            try:
                kid,key = await fetch_key(async_get_clientsession(self.hass),
                    user_input[CONF_USERNAME], user_input[CONF_PASSWORD], self._address)
            except Exception:
                errors["base"] = "account_failed"
            else:
                result = await self._finish(kid,key)
                if not isinstance(result,str):
                    return result
                errors["base"] = result
        return self.async_show_form(step_id="account", errors=errors,
            data_schema=vol.Schema({vol.Required(CONF_USERNAME):str,vol.Required(CONF_PASSWORD):PASSWORD}))

    async def _finish(self, kid, key):
        try:
            check_key(kid,key)
        except (ValueError,TypeError):
            return "invalid_key"
        info = bluetooth.async_last_service_info(self.hass,self._address,connectable=True)
        if info is None:
            return "cannot_connect"
        state = parse_state(info.service_data, info.manufacturer_data)
        if state is None or not state.calibrated or (state.chain_length > 1 and not (state.chain_length == 2 and state.group_master)):
            return "not_ready"
        device = bluetooth.async_ble_device_from_address(self.hass,self._address,connectable=True)
        if device is None:
            return "cannot_connect"
        driver = CurtainDriver(device,kid,key)
        slave = None
        try:
            await driver.verify_key()
            if state.chain_length == 2:
                slave = await driver.read_pair(self._address)
                # Independent advertisement from the exact secondary motor.
                other = bluetooth.async_last_service_info(self.hass,slave,connectable=False)
                if other is None:
                    _LOGGER.warning("Curtain 4 partner confirmation failed: exact partner advertisement absent")
                    return "pair_unconfirmed"
                other_state = parse_state(other.service_data,other.manufacturer_data)
                if (other_state is None or not other_state.calibrated
                    or other_state.chain_length not in (1, 2) or other_state.group_master):
                    _LOGGER.warning("Curtain 4 partner confirmation failed: model_recognized=%s calibrated=%s chain_length=%s master=%s",
                                    other_state is not None, bool(other_state and other_state.calibrated),
                                    other_state.chain_length if other_state else None, bool(other_state and other_state.group_master))
                    return "pair_unconfirmed"
                # Independently confirm the same partner a second time before
                # enrolling, including units which advertise chain length 1.
                if await driver.read_pair(self._address) != slave:
                    return "pair_unconfirmed"
        except Exception as err:
            stage = driver.diagnostic_stage
            # Only stage, response status/length and exception type: no raw frames,
            # credentials, secrets or plaintext. Keep all enrollment checks intact.
            _LOGGER.warning("Curtain 4 setup failed: stage=%s reply=%s error_type=%s",
                            stage, driver.diagnostic_reply, type(err).__name__)
            if stage == "gatt_connect":
                return "gatt_failed"
            if stage == "session_handshake":
                return "session_failed"
            if stage == "paired_chain":
                return "chain_read_failed"
            return "cannot_connect"
        finally:
            try:
                await driver.close_connection()
            except Exception:
                pass
        return self.async_create_entry(title=self._name,data={
            CONF_ADDRESS:self._address, CONF_KEY_ID:kid, CONF_KEY:key, CONF_SLAVE_ADDRESS:slave})
