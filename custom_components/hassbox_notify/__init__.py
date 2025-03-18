from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant


from .const import DOMAIN
from .utils.store import async_load_from_store
from .data_client import HassBoxDataClient

from homeassistant.components import persistent_notification

auto_forward = True


async def async_setup(hass: HomeAssistant, config_entry: ConfigEntry) -> bool:

    config = await async_load_from_store(hass, "hassbox_notify.config") or None
    hass.data[DOMAIN] = dataClient = HassBoxDataClient(
        hass=hass, config=config)

    async def handle_notification(type, dist) -> None:
        if auto_forward is False or type != "added":
            return

        for notification_id in dist.keys():
            if notification_id.startswith("hassbox_notify"):
                return
            notification = dist[notification_id]

            message = None
            if notification['title']:
                message = notification['title']
            else:
                message = notification['message']

            if message is None:
                return

            await dataClient.send({"wechat": True, "message": message[:20]})

    persistent_notification.async_register_callback(hass, handle_notification)

    async def handle_notify(call) -> None:
        await dataClient.send(call.data)

    hass.services.async_register(DOMAIN, "hassbox_notify", handle_notify)
    return True


async def async_setup_entry(hass: HomeAssistant, config_entry: ConfigEntry) -> bool:
    config_entry.add_update_listener(async_config_entry_update)
    return True


async def async_config_entry_update(hass, config_entry) -> None:
    global auto_forward
    auto_forward = config_entry.data['auto_forward']
