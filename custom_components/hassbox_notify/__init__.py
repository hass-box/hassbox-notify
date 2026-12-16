"""HassBox 通知集成。"""

from __future__ import annotations

import logging
from typing import Any

import voluptuous as vol
from homeassistant.components import persistent_notification
from homeassistant.components.frontend import async_remove_panel
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import config_validation as cv
from homeassistant.loader import async_get_integration
from homeassistant.util.uuid import random_uuid_hex

from .base import (
    HassBoxNotify,
    generate_notification_code,
    normalize_channels,
)
from .const import (
    BUILTIN_NOTIFICATION_AUTO_FORWARD,
    BUILTIN_NOTIFICATION_CODE,
    BUILTIN_NOTIFICATION_NAME,
    CONF_AUTO_FORWARD,
    CONF_CHANNELS,
    CONF_GROUPS,
    CONF_INSTANCE_ID,
    CONF_INSTANCE_NAME,
    CONF_NOTIFICATIONS,
    CONF_RECORDS,
    CONF_SERVICE_ID,
    CONF_TOKEN,
    DOMAIN,
    PANEL_URL_PATH,
    STORAGE_KEY,
)
from .frontend import async_register_frontend
from .utils.store import async_load_from_store, async_remove_store
from .websocket import async_register_websocket_commands

_LOGGER = logging.getLogger(__name__)

SERVICE_SCHEMA = vol.Schema(
    {
        vol.Optional("message"): cv.string,
        vol.Optional("title"): cv.string,
        vol.Optional("notification"): vol.Any(cv.string, cv.positive_int),
        vol.Optional("channels"): vol.All(cv.ensure_list, [cv.string]),
        vol.Optional("wecom"): cv.boolean,
        vol.Optional("wechat"): cv.boolean,
    }
)

SEND_NOTIFICATION_SCHEMA = vol.Schema(
    {vol.Required("notification"): vol.Any(cv.string, cv.positive_int)}
)


def _notifications_with_codes(items: Any) -> list[dict[str, Any]]:
    """为旧数据补齐通知编码，并确保内置的自动转发通知存在。"""
    result: list[dict[str, Any]] = []
    for item in items or []:
        record = dict(item)
        if not record.get("code"):
            record["code"] = generate_notification_code()
        result.append(record)

    if not any(
        item.get("builtin") == BUILTIN_NOTIFICATION_AUTO_FORWARD
        for item in result
    ):
        result.insert(
            0,
            {
                "id": max([int(item.get("id", 0)) for item in result] + [0]) + 1,
                "code": BUILTIN_NOTIFICATION_CODE,
                "name": BUILTIN_NOTIFICATION_NAME,
                "contents": [],
                "mediaItems": [],
                "enabled": True,
                "mode": "all",
                "channels": [],
                "userIds": [],
                "triggerMode": "manual",
                "builtin": BUILTIN_NOTIFICATION_AUTO_FORWARD,
            },
        )
    return result


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """装配通知服务、面板、WS 命令和自动转发。"""
    stored = await async_load_from_store(hass, STORAGE_KEY) or {}
    config: dict[str, Any] = {
        CONF_TOKEN: stored.get(CONF_TOKEN) or entry.data.get(CONF_TOKEN, ""),
        CONF_SERVICE_ID: stored.get(CONF_SERVICE_ID)
        or entry.data.get(CONF_SERVICE_ID, ""),
        CONF_INSTANCE_ID: entry.data.get(CONF_INSTANCE_ID)
        or stored.get(CONF_INSTANCE_ID)
        or random_uuid_hex(),
        CONF_INSTANCE_NAME: entry.data.get(CONF_INSTANCE_NAME)
        or stored.get(CONF_INSTANCE_NAME)
        or "Home Assistant",
        CONF_AUTO_FORWARD: entry.options.get(
            CONF_AUTO_FORWARD,
            entry.data.get(CONF_AUTO_FORWARD, stored.get(CONF_AUTO_FORWARD, True)),
        ),
        CONF_NOTIFICATIONS: _notifications_with_codes(
            stored.get(CONF_NOTIFICATIONS, [])
        ),
        CONF_GROUPS: stored.get(CONF_GROUPS, []),
        CONF_CHANNELS: normalize_channels(
            stored.get(CONF_CHANNELS), stored.get("webhook_url", "")
        ),
        CONF_RECORDS: stored.get(CONF_RECORDS, []),
    }

    notify = HassBoxNotify(hass, entry, config)
    hass.data[DOMAIN] = notify

    async_register_websocket_commands(hass)

    integration = await async_get_integration(hass, DOMAIN)
    await async_register_frontend(hass, integration.version)

    async def handle_notification(type: str, dist: dict) -> None:
        current = hass.data.get(DOMAIN)
        if isinstance(current, HassBoxNotify):
            await current.async_handle_notification(type, dist)

    unsub = persistent_notification.async_register_callback(
        hass, handle_notification
    )
    if callable(unsub):
        notify.notification_unsub = unsub

    async def handle_notify(call: ServiceCall) -> None:
        current = hass.data.get(DOMAIN)
        if not isinstance(current, HassBoxNotify):
            raise HomeAssistantError("HassBox 通知集成未加载")
        data = dict(call.data)
        channels = data.pop("channels", None)
        wechat = data.pop("wechat", None)
        wecom = data.pop("wecom", None)
        if wechat is not None:
            _LOGGER.warning(
                "hassbox_notify: 字段 wechat 已废弃，请改用 wecom"
            )
            if wecom is None:
                wecom = bool(wechat)
        await current.async_send(data, channels=channels, wecom=wecom)

    async def handle_send_notification(call: ServiceCall) -> None:
        current = hass.data.get(DOMAIN)
        if not isinstance(current, HassBoxNotify):
            raise HomeAssistantError("HassBox 通知集成未加载")
        await current.async_send({"notification": call.data["notification"]})

    if not hass.services.has_service(DOMAIN, "hassbox_notify"):
        hass.services.async_register(
            DOMAIN,
            "hassbox_notify",
            handle_notify,
            schema=SERVICE_SCHEMA,
        )

    if not hass.services.has_service(DOMAIN, "send_notification"):
        hass.services.async_register(
            DOMAIN,
            "send_notification",
            handle_send_notification,
            schema=SEND_NOTIFICATION_SCHEMA,
        )

    async def async_update_listener(
        hass: HomeAssistant, updated_entry: ConfigEntry
    ) -> None:
        current = hass.data.get(DOMAIN)
        if isinstance(current, HassBoxNotify):
            await current.async_apply_entry()

    entry.async_on_unload(entry.add_update_listener(async_update_listener))

    await notify.async_save_config()
    await notify.async_start()
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """卸载集成。"""
    async_remove_panel(hass, PANEL_URL_PATH)

    notify = hass.data.get(DOMAIN)
    if isinstance(notify, HassBoxNotify):
        await notify.async_stop()
        if callable(notify.notification_unsub):
            notify.notification_unsub()

    if hass.services.has_service(DOMAIN, "hassbox_notify"):
        hass.services.async_remove(DOMAIN, "hassbox_notify")

    if hass.services.has_service(DOMAIN, "send_notification"):
        hass.services.async_remove(DOMAIN, "send_notification")

    hass.data.pop(DOMAIN, None)
    return True


async def async_reload_entry(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """重载集成。"""
    await async_unload_entry(hass, entry)
    await async_setup_entry(hass, entry)


async def async_remove_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """删除配置条目时清理本地存储。"""
    await async_remove_store(hass, STORAGE_KEY)
    return True
