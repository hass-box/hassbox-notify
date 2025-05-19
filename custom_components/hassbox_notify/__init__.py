from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant

from .const import DOMAIN
from .utils.store import async_load_from_store, async_remove_store
from .data_client import HassBoxDataClient

from homeassistant.components import persistent_notification

auto_forward = True


async def async_setup(hass: HomeAssistant, config_entry: ConfigEntry) -> bool:
    config = await async_load_from_store(hass, "hassbox_notify.config") or None
    hass.data[DOMAIN] = dataClient = HassBoxDataClient(hass=hass, config=config)

    async def handle_notification(type, dist) -> None:
        if type == "removed":
            for notification_id in dist.keys():
                if notification_id.startswith("hassbox_notify"):
                    await dataClient.clear()
            return

        if auto_forward is False or type != "added":
            return

        for notification_id in dist.keys():
            if notification_id.startswith("hassbox_notify"):
                return
            notification = dist[notification_id]
            await dataClient.forward(notification_id, notification)

    persistent_notification.async_register_callback(hass, handle_notification)

    async def handle_notify(call) -> None:
        await dataClient.send(call.data)

    hass.services.async_register(DOMAIN, "hassbox_notify", handle_notify)
    return True


async def async_setup_entry(hass: HomeAssistant, config_entry: ConfigEntry) -> bool:
    global auto_forward
    auto_forward = config_entry.data['auto_forward']
    config_entry.add_update_listener(async_config_entry_update)
    return True


async def async_remove_entry(hass: HomeAssistant, config_entry: ConfigEntry) -> bool:
    await async_remove_store(hass, "hassbox_notify.config")
    hass.data.pop(DOMAIN, None)
    return True


async def async_config_entry_update(hass, config_entry) -> None:
    global auto_forward
    auto_forward = config_entry.data['auto_forward']
