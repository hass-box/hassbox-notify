from homeassistant.config_entries import ConfigFlow, OptionsFlow
from homeassistant.core import callback
import voluptuous as vol

from .const import DOMAIN
from .utils.store import async_load_from_store

from .data_client import HassBoxDataClient


class HassBoxNotifyConfigFlow(ConfigFlow, domain=DOMAIN):

    VERSION = 1

    async def async_step_user(self, user_input=None):
        if self._async_current_entries():
            return self.async_abort(reason="single_instance_allowed")
        if self.hass.data.get(DOMAIN):
            return self.async_abort(reason="single_instance_allowed")

        config = await async_load_from_store(self.hass, "hassbox_notify.config") or None

        self.data_client = HassBoxDataClient(hass=self.hass, config=config)
        result = await self.data_client.get_qrcode()

        if "errcode" in result and result["errcode"] == 200:
            return self.async_create_entry(title="HassBox 微信通知", data={
                "auto_forward": True
            })

        if "ticket" not in result:
            return self.async_abort(
                reason="qrcode_error",
                description_placeholders={"errmsg": result["errmsg"]},
            )

        return self.async_show_form(
            step_id="bind",
            description_placeholders={
                "qr_image": '<img src="https://mp.weixin.qq.com/cgi-bin/showqrcode?ticket=' + result["ticket"] + '" width="200"/>'
            },
        )

    async def async_step_bind(self, user_input=None):
        result = await self.data_client.check_state()

        if result["errcode"] != 0:
            return self.async_abort(
                reason="qrcode_error",
                description_placeholders={"errmsg": result["errmsg"]},
            )

        config = await async_load_from_store(self.hass, "hassbox_notify.config") or None

        data_schema = {
            vol.Required("auto_forward", default=True): bool,
        }
        return self.async_show_form(
            step_id="setting", data_schema=vol.Schema(data_schema), description_placeholders={"service_id": config["service_id"]},
        )

    async def async_step_setting(self, user_input=None):
        auto_forward = user_input['auto_forward']
        return self.async_create_entry(
            title="HassBox 微信通知",
            data={
                "auto_forward": auto_forward
            }
        )

    @staticmethod
    @callback
    def async_get_options_flow(config_entry):
        return HassBoxNotifyOptionsFlowHandler(config_entry)


class HassBoxNotifyOptionsFlowHandler(OptionsFlow):

    def __init__(self, config_entry):
        self.config_entry = config_entry

    async def async_step_init(self, user_input=None):
        config = await async_load_from_store(self.hass, "hassbox_notify.config") or None
        if config is None or "token" not in config:
            self.data_client = HassBoxDataClient(hass=self.hass, config=config)
            result = await self.data_client.get_qrcode()

            if "ticket" not in result:
                return self.async_abort(
                    reason="qrcode_error",
                    description_placeholders={"errmsg": result["errmsg"]},
                )

            return self.async_show_form(
                step_id="bind",
                description_placeholders={
                    "qr_image": '<img src="https://mp.weixin.qq.com/cgi-bin/showqrcode?ticket=' + result["ticket"] + '" width="200"/>'
                },
            )

        auto_forward = self.config_entry.data["auto_forward"]
        data_schema = {
            vol.Required("auto_forward", default=auto_forward): bool,
        }
        return self.async_show_form(
            step_id="setting", data_schema=vol.Schema(data_schema), description_placeholders={"service_id": config["service_id"]},
        )

    async def async_step_bind(self, user_input=None):
        result = await self.data_client.check_state()

        if result["errcode"] != 0:
            return self.async_abort(
                reason="qrcode_error",
                description_placeholders={"errmsg": result["errmsg"]},
            )

        config = await async_load_from_store(self.hass, "hassbox_notify.config") or None

        data_schema = {
            vol.Required("auto_forward", default=True): bool,
        }
        return self.async_show_form(
            step_id="setting", data_schema=vol.Schema(data_schema), description_placeholders={"service_id": config["service_id"]},
        )

    async def async_step_setting(self, user_input=None):
        auto_forward = user_input['auto_forward']
        self.hass.config_entries.async_update_entry(self.config_entry, data={"auto_forward": auto_forward})
        return self.async_create_entry(
            title="HassBox 微信通知",
            data={
                "auto_forward": auto_forward
            }
        )
