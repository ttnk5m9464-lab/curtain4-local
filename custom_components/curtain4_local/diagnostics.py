"""No credential or raw configuration in downloadable diagnostics."""
async def async_get_config_entry_diagnostics(hass, config_entry):
    return {"integration":"curtain4_local","credential_fields":"redacted","entry_title":config_entry.title}
