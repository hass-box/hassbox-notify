"""侧边栏面板使用的 WebSocket 命令。"""

from __future__ import annotations

import logging
from typing import Any

import voluptuous as vol
from homeassistant.components import websocket_api
from homeassistant.components.websocket_api import websocket_command
from homeassistant.core import HomeAssistant, callback

from ..base import HassBoxNotify
from ..const import DOMAIN

_LOGGER = logging.getLogger(__name__)

WS_REGISTERED = f"{DOMAIN}.ws_registered"


def _get_notify(hass: HomeAssistant) -> HassBoxNotify:
    notify = hass.data.get(DOMAIN)
    if not isinstance(notify, HassBoxNotify):
        raise RuntimeError("HassBox 通知集成未加载")
    return notify


@callback
def async_register_websocket_commands(hass: HomeAssistant) -> None:
    """幂等注册所有面板命令。"""
    if hass.data.get(WS_REGISTERED):
        return

    websocket_api.async_register_command(hass, ws_get_state)
    websocket_api.async_register_command(hass, ws_get_bind_qrcode)
    websocket_api.async_register_command(hass, ws_check_bind)
    websocket_api.async_register_command(hass, ws_refresh_status)
    websocket_api.async_register_command(hass, ws_get_members)
    websocket_api.async_register_command(hass, ws_set_member_state)
    websocket_api.async_register_command(hass, ws_get_notifications)
    websocket_api.async_register_command(hass, ws_save_notification)
    websocket_api.async_register_command(hass, ws_create_group)
    websocket_api.async_register_command(hass, ws_rename_group)
    websocket_api.async_register_command(hass, ws_reorder_groups)
    websocket_api.async_register_command(hass, ws_move_notification)
    websocket_api.async_register_command(hass, ws_delete_notification)
    websocket_api.async_register_command(hass, ws_reorder_notifications)
    websocket_api.async_register_command(hass, ws_get_send_records)
    websocket_api.async_register_command(hass, ws_clear_send_records)
    websocket_api.async_register_command(hass, ws_get_channels)
    websocket_api.async_register_command(hass, ws_save_channel)
    websocket_api.async_register_command(hass, ws_delete_channel)
    websocket_api.async_register_command(hass, ws_send_test)
    websocket_api.async_register_command(hass, ws_unbind)
    websocket_api.async_register_command(hass, ws_set_auto_forward)
    hass.data[WS_REGISTERED] = True


@websocket_command({vol.Required("type"): "hassbox/notify/get_state"})
@websocket_api.require_admin
@websocket_api.async_response
async def ws_get_state(
    hass: HomeAssistant, connection: Any, msg: dict[str, Any]
) -> None:
    try:
        connection.send_result(msg["id"], _get_notify(hass).state())
    except Exception as err:  # noqa: BLE001
        connection.send_error(msg["id"], "hassbox_notify_error", str(err))


@websocket_command({vol.Required("type"): "hassbox/notify/check_bind"})
@websocket_api.require_admin
@websocket_api.async_response
async def ws_check_bind(
    hass: HomeAssistant, connection: Any, msg: dict[str, Any]
) -> None:
    try:
        notify = _get_notify(hass)
        result = await notify.async_check_bind()
        connection.send_result(
            msg["id"], {"result": result, "state": notify.state()}
        )
    except Exception as err:  # noqa: BLE001
        connection.send_error(msg["id"], "hassbox_notify_error", str(err))


@websocket_command({vol.Required("type"): "hassbox/notify/get_bind_qrcode"})
@websocket_api.require_admin
@websocket_api.async_response
async def ws_get_bind_qrcode(
    hass: HomeAssistant, connection: Any, msg: dict[str, Any]
) -> None:
    try:
        notify = _get_notify(hass)
        result = await notify.async_bind_qrcode()
        connection.send_result(
            msg["id"], {"result": result, "state": notify.state()}
        )
    except Exception as err:  # noqa: BLE001
        connection.send_error(msg["id"], "hassbox_notify_error", str(err))


@websocket_command({vol.Required("type"): "hassbox/notify/refresh_status"})
@websocket_api.require_admin
@websocket_api.async_response
async def ws_refresh_status(
    hass: HomeAssistant, connection: Any, msg: dict[str, Any]
) -> None:
    try:
        notify = _get_notify(hass)
        await notify.async_refresh_status()
        connection.send_result(msg["id"], notify.state())
    except Exception as err:  # noqa: BLE001
        connection.send_error(msg["id"], "hassbox_notify_error", str(err))


@websocket_command({vol.Required("type"): "hassbox/notify/get_members"})
@websocket_api.require_admin
@websocket_api.async_response
async def ws_get_members(
    hass: HomeAssistant, connection: Any, msg: dict[str, Any]
) -> None:
    try:
        result = await _get_notify(hass).async_members()
        connection.send_result(msg["id"], result)
    except Exception as err:  # noqa: BLE001
        connection.send_error(msg["id"], "hassbox_notify_error", str(err))


@websocket_command(
    {
        vol.Required("type"): "hassbox/notify/set_member_state",
        vol.Required("userId"): str,
        vol.Required("state"): vol.In([-1, 0, 1]),
    }
)
@websocket_api.require_admin
@websocket_api.async_response
async def ws_set_member_state(
    hass: HomeAssistant, connection: Any, msg: dict[str, Any]
) -> None:
    try:
        notify = _get_notify(hass)
        await notify.async_set_member_state(msg["userId"], msg["state"])
        result = await notify.async_members()
        connection.send_result(msg["id"], result)
    except Exception as err:  # noqa: BLE001
        connection.send_error(msg["id"], "hassbox_notify_error", str(err))


@websocket_command({vol.Required("type"): "hassbox/notify/get_notifications"})
@websocket_api.require_admin
@websocket_api.async_response
async def ws_get_notifications(
    hass: HomeAssistant, connection: Any, msg: dict[str, Any]
) -> None:
    try:
        result = await _get_notify(hass).async_notifications()
        connection.send_result(msg["id"], result)
    except Exception as err:  # noqa: BLE001
        connection.send_error(msg["id"], "hassbox_notify_error", str(err))


@websocket_command(
    {
        vol.Required("type"): "hassbox/notify/save_notification",
        vol.Optional("notificationId", default=0): vol.Coerce(int),
        vol.Required("name"): str,
        vol.Required("contents"): [
            vol.Schema(
                {
                    vol.Optional("text", default=""): str,
                    vol.Optional("entities", default=[]): [
                        vol.Schema(
                            {
                                vol.Required("entityId"): str,
                                vol.Optional("field", default=""): str,
                            }
                        )
                    ],
                }
            )
        ],
        vol.Required("mediaItems"): [
            vol.Schema(
                {
                    vol.Required("type"): vol.In(["image", "video"]),
                    vol.Required("source"): vol.In(["camera", "file", "url"]),
                    vol.Required("value"): str,
                    vol.Optional("duration", default=5): vol.Coerce(int),
                }
            )
        ],
        vol.Optional("enabled", default=True): bool,
        vol.Required("mode"): vol.In(["all", "partial"]),
        vol.Optional("channels", default=[]): [str],
        vol.Optional("userIds", default=[]): [str],
        vol.Optional("triggerMode", default="manual"): vol.In(
            ["manual", "automation"]
        ),
        vol.Optional("group", default=""): vol.All(str, vol.Length(max=32)),
    }
)
@websocket_api.require_admin
@websocket_api.async_response
async def ws_save_notification(
    hass: HomeAssistant, connection: Any, msg: dict[str, Any]
) -> None:
    try:
        notify = _get_notify(hass)
        result = await notify.async_save_notification(
            {
                "notificationId": msg["notificationId"],
                "name": msg["name"],
                "contents": msg["contents"],
                "mediaItems": msg["mediaItems"],
                "enabled": msg["enabled"],
                "mode": msg["mode"],
                "channels": msg["channels"],
                "userIds": msg["userIds"],
                "triggerMode": msg["triggerMode"],
                "group": msg["group"],
            }
        )
        connection.send_result(
            msg["id"], {"result": result, "state": notify.state()}
        )
    except Exception as err:  # noqa: BLE001
        connection.send_error(msg["id"], "hassbox_notify_error", str(err))


@websocket_command(
    {
        vol.Required("type"): "hassbox/notify/create_group",
        vol.Required("name"): str,
    }
)
@websocket_api.require_admin
@websocket_api.async_response
async def ws_create_group(
    hass: HomeAssistant, connection: Any, msg: dict[str, Any]
) -> None:
    try:
        notify = _get_notify(hass)
        result = await notify.async_create_group(msg["name"])
        connection.send_result(msg["id"], result)
    except Exception as err:  # noqa: BLE001
        connection.send_error(msg["id"], "hassbox_notify_error", str(err))


@websocket_command(
    {
        vol.Required("type"): "hassbox/notify/rename_group",
        vol.Required("oldName"): str,
        vol.Required("newName"): str,
    }
)
@websocket_api.require_admin
@websocket_api.async_response
async def ws_rename_group(
    hass: HomeAssistant, connection: Any, msg: dict[str, Any]
) -> None:
    try:
        notify = _get_notify(hass)
        result = await notify.async_rename_group(
            msg["oldName"], msg["newName"]
        )
        connection.send_result(msg["id"], result)
    except Exception as err:  # noqa: BLE001
        connection.send_error(msg["id"], "hassbox_notify_error", str(err))


@websocket_command(
    {
        vol.Required("type"): "hassbox/notify/reorder_groups",
        vol.Required("groups"): [str],
    }
)
@websocket_api.require_admin
@websocket_api.async_response
async def ws_reorder_groups(
    hass: HomeAssistant, connection: Any, msg: dict[str, Any]
) -> None:
    try:
        notify = _get_notify(hass)
        result = await notify.async_reorder_groups(msg["groups"])
        connection.send_result(msg["id"], result)
    except Exception as err:  # noqa: BLE001
        connection.send_error(msg["id"], "hassbox_notify_error", str(err))


@websocket_command(
    {
        vol.Required("type"): "hassbox/notify/move_notification",
        vol.Required("notificationId"): vol.Coerce(int),
        vol.Optional("group", default=""): str,
        vol.Optional("index"): vol.Coerce(int),
    }
)
@websocket_api.require_admin
@websocket_api.async_response
async def ws_move_notification(
    hass: HomeAssistant, connection: Any, msg: dict[str, Any]
) -> None:
    try:
        notify = _get_notify(hass)
        result = await notify.async_move_notification(
            msg["notificationId"], msg["group"], msg.get("index")
        )
        connection.send_result(msg["id"], result)
    except Exception as err:  # noqa: BLE001
        connection.send_error(msg["id"], "hassbox_notify_error", str(err))


@websocket_command(
    {
        vol.Required("type"): "hassbox/notify/delete_notification",
        vol.Required("notificationId"): vol.Coerce(int),
    }
)
@websocket_api.require_admin
@websocket_api.async_response
async def ws_delete_notification(
    hass: HomeAssistant, connection: Any, msg: dict[str, Any]
) -> None:
    try:
        notify = _get_notify(hass)
        result = await notify.async_delete_notification(msg["notificationId"])
        connection.send_result(
            msg["id"], {"result": result, "state": notify.state()}
        )
    except Exception as err:  # noqa: BLE001
        connection.send_error(msg["id"], "hassbox_notify_error", str(err))


@websocket_command(
    {
        vol.Required("type"): "hassbox/notify/reorder_notifications",
        vol.Required("notificationIds"): [vol.Coerce(int)],
    }
)
@websocket_api.require_admin
@websocket_api.async_response
async def ws_reorder_notifications(
    hass: HomeAssistant, connection: Any, msg: dict[str, Any]
) -> None:
    try:
        notify = _get_notify(hass)
        result = await notify.async_reorder_notifications(msg["notificationIds"])
        connection.send_result(
            msg["id"], {"result": result, "state": notify.state()}
        )
    except Exception as err:  # noqa: BLE001
        connection.send_error(msg["id"], "hassbox_notify_error", str(err))


@websocket_command(
    {
        vol.Required("type"): "hassbox/notify/get_send_records",
        vol.Optional("limit", default=0): vol.Coerce(int),
        vol.Optional("offset", default=0): vol.Coerce(int),
    }
)
@websocket_api.require_admin
@websocket_api.async_response
async def ws_get_send_records(
    hass: HomeAssistant, connection: Any, msg: dict[str, Any]
) -> None:
    try:
        notify = _get_notify(hass)
        connection.send_result(
            msg["id"], notify.records_state(msg["limit"], msg["offset"])
        )
    except Exception as err:  # noqa: BLE001
        connection.send_error(msg["id"], "hassbox_notify_error", str(err))


@websocket_command({vol.Required("type"): "hassbox/notify/clear_send_records"})
@websocket_api.require_admin
@websocket_api.async_response
async def ws_clear_send_records(
    hass: HomeAssistant, connection: Any, msg: dict[str, Any]
) -> None:
    try:
        notify = _get_notify(hass)
        connection.send_result(msg["id"], await notify.async_clear_records())
    except Exception as err:  # noqa: BLE001
        connection.send_error(msg["id"], "hassbox_notify_error", str(err))


@websocket_command({vol.Required("type"): "hassbox/notify/get_channels"})
@websocket_api.require_admin
@websocket_api.async_response
async def ws_get_channels(
    hass: HomeAssistant, connection: Any, msg: dict[str, Any]
) -> None:
    try:
        connection.send_result(msg["id"], _get_notify(hass).channels_state())
    except Exception as err:  # noqa: BLE001
        connection.send_error(msg["id"], "hassbox_notify_error", str(err))


@websocket_command(
    {
        vol.Required("type"): "hassbox/notify/save_channel",
        vol.Optional("channelId", default=""): str,
        vol.Optional("channelType", default=""): str,
        vol.Optional("name"): str,
        vol.Optional("enabled"): bool,
        vol.Optional("url"): str,
        vol.Optional("method"): str,
        vol.Optional("headers"): str,
        vol.Optional("body"): str,
    }
)
@websocket_api.require_admin
@websocket_api.async_response
async def ws_save_channel(
    hass: HomeAssistant, connection: Any, msg: dict[str, Any]
) -> None:
    try:
        notify = _get_notify(hass)
        result = await notify.async_save_channel(
            {
                "id": msg["channelId"],
                "type": msg["channelType"],
                "name": msg.get("name"),
                "enabled": msg.get("enabled"),
                "url": msg.get("url"),
                "method": msg.get("method"),
                "headers": msg.get("headers"),
                "body": msg.get("body"),
            }
        )
        connection.send_result(
            msg["id"], {"result": result, "state": notify.state()}
        )
    except Exception as err:  # noqa: BLE001
        connection.send_error(msg["id"], "hassbox_notify_error", str(err))


@websocket_command(
    {
        vol.Required("type"): "hassbox/notify/delete_channel",
        vol.Required("channelId"): str,
    }
)
@websocket_api.require_admin
@websocket_api.async_response
async def ws_delete_channel(
    hass: HomeAssistant, connection: Any, msg: dict[str, Any]
) -> None:
    try:
        notify = _get_notify(hass)
        result = await notify.async_delete_channel(msg["channelId"])
        connection.send_result(
            msg["id"], {"result": result, "state": notify.state()}
        )
    except Exception as err:  # noqa: BLE001
        connection.send_error(msg["id"], "hassbox_notify_error", str(err))


@websocket_command(
    {
        vol.Required("type"): "hassbox/notify/send_test",
        vol.Optional("channels"): [str],
        vol.Optional("testType"): str,
        vol.Optional("image"): str,
        vol.Optional("video"): str,
    }
)
@websocket_api.require_admin
@websocket_api.async_response
async def ws_send_test(
    hass: HomeAssistant, connection: Any, msg: dict[str, Any]
) -> None:
    try:
        result = await _get_notify(hass).async_send_test(
            msg.get("channels"),
            msg.get("testType"),
            msg.get("image"),
            msg.get("video"),
        )
        connection.send_result(msg["id"], result)
    except Exception as err:  # noqa: BLE001
        connection.send_error(msg["id"], "hassbox_notify_error", str(err))


@websocket_command({vol.Required("type"): "hassbox/notify/unbind"})
@websocket_api.require_admin
@websocket_api.async_response
async def ws_unbind(
    hass: HomeAssistant, connection: Any, msg: dict[str, Any]
) -> None:
    try:
        notify = _get_notify(hass)
        await notify.async_unbind()
        connection.send_result(msg["id"], notify.state())
    except Exception as err:  # noqa: BLE001
        connection.send_error(msg["id"], "hassbox_notify_error", str(err))


@websocket_command(
    {
        vol.Required("type"): "hassbox/notify/set_auto_forward",
        vol.Required("auto_forward"): bool,
    }
)
@websocket_api.require_admin
@websocket_api.async_response
async def ws_set_auto_forward(
    hass: HomeAssistant, connection: Any, msg: dict[str, Any]
) -> None:
    try:
        notify = _get_notify(hass)
        await notify.async_set_auto_forward(msg["auto_forward"])
        connection.send_result(msg["id"], notify.state())
    except Exception as err:  # noqa: BLE001
        connection.send_error(msg["id"], "hassbox_notify_error", str(err))

