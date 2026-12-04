"""HassBox 通知配置流程。"""

from __future__ import annotations

import voluptuous as vol
from homeassistant.config_entries import ConfigFlow, OptionsFlow
from homeassistant.core import callback
from homeassistant.util.uuid import random_uuid_hex

from .const import (
    CONF_AUTO_FORWARD,
    CONF_INSTANCE_ID,
    CONF_INSTANCE_NAME,
    CONF_SERVICE_ID,
    CONF_TOKEN,
    DOMAIN,
    STORAGE_KEY,
)
from .utils.store import async_load_from_store


class HassBoxNotifyConfigFlow(ConfigFlow, domain=DOMAIN):
    """单实例配置：具体开通和绑定在侧边栏面板完成。"""

    VERSION = 1

    async def async_step_user(self, user_input=None):
        if self._async_current_entries():
            return self.async_abort(reason="single_instance_allowed")
        if self.hass.data.get(DOMAIN):
            return self.async_abort(reason="single_instance_allowed")

        stored = await async_load_from_store(self.hass, STORAGE_KEY) or {}
        return self.async_create_entry(
            title="HassBox 通知",
            data={
                CONF_AUTO_FORWARD: stored.get(CONF_AUTO_FORWARD, True),
                CONF_TOKEN: stored.get(CONF_TOKEN, ""),
                CONF_SERVICE_ID: stored.get(CONF_SERVICE_ID, ""),
                CONF_INSTANCE_ID: stored.get(CONF_INSTANCE_ID)
                or random_uuid_hex(),
                CONF_INSTANCE_NAME: stored.get(CONF_INSTANCE_NAME)
                or "Home Assistant",
            },
        )

    @staticmethod
    @callback
    def async_get_options_flow(config_entry):
        return HassBoxNotifyOptionsFlowHandler()


class HassBoxNotifyOptionsFlowHandler(OptionsFlow):
    """只在系统设置里保留自动转发开关。"""

    async def async_step_init(self, user_input=None):
        if user_input is not None:
            return self.async_create_entry(title="", data=user_input)

        current = self.config_entry.options.get(
            CONF_AUTO_FORWARD,
            self.config_entry.data.get(CONF_AUTO_FORWARD, True),
        )
        return self.async_show_form(
            step_id="init",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_AUTO_FORWARD, default=current): bool,
                }
            ),
        )
