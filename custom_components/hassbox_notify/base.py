"""HassBox 通知运行状态与业务方法。"""

from __future__ import annotations

import base64
import json
import logging
import mimetypes
import os
import tempfile
from datetime import timedelta
from pathlib import Path
from typing import Any

import homeassistant.util.dt as dt_util
from homeassistant.components import persistent_notification
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import TemplateError
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.event import async_track_time_interval
from homeassistant.helpers.template import Template
from homeassistant.util.dt import as_local
from homeassistant.util.uuid import random_uuid_hex

from .const import (
    BUILTIN_CHANNELS,
    BUILTIN_NOTIFICATION_AUTO_FORWARD,
    CHANNEL_TYPE_PERSISTENT,
    CHANNEL_TYPE_WEBHOOK,
    CHANNEL_TYPE_WECOM,
    CHANNEL_TYPE_WECOM_BOT,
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
    MAX_SEND_RECORDS,
    STORAGE_KEY,
)
from .data_client import HassBoxDataClient
from .utils.store import async_save_to_store
from .wecom_media import async_upload_media

_LOGGER = logging.getLogger(__name__)

EVENT_UPDATED = f"{DOMAIN}_updated"


def generate_notification_code() -> str:
    """生成对外的通知 ID。"""
    return random_uuid_hex()[:8]


def public_notification_code(code: Any) -> str:
    """去掉历史数据中的 hb- 前缀，统一使用纯 ID。"""
    return str(code or "").strip().removeprefix("hb-")

WEBHOOK_METHODS = ("POST", "PUT", "PATCH", "GET")


def _normalize_webhook(item: dict[str, Any]) -> dict[str, Any] | None:
    url = str(item.get("url") or "").strip()
    if not url:
        return None
    method = str(item.get("method") or "POST").upper()
    if method not in WEBHOOK_METHODS:
        method = "POST"
    return {
        "id": str(item.get("id") or "").strip() or "webhook_" + random_uuid_hex()[:8],
        "type": CHANNEL_TYPE_WEBHOOK,
        "name": str(item.get("name") or "Webhook 通道").strip()[:64],
        "enabled": bool(item.get("enabled", True)),
        "url": url,
        "method": method,
        "headers": str(item.get("headers") or ""),
        "body": str(item.get("body") or ""),
    }


def _normalize_wecom_bot(item: dict[str, Any]) -> dict[str, Any] | None:
    url = str(item.get("url") or "").strip()
    if not url:
        return None
    return {
        "id": str(item.get("id") or "").strip()
        or "wecom_bot_" + random_uuid_hex()[:8],
        "type": CHANNEL_TYPE_WECOM_BOT,
        "name": str(item.get("name") or "企业微信群机器人").strip()[:64],
        "enabled": bool(item.get("enabled", True)),
        "url": url,
    }


def normalize_channels(
    raw: Any, legacy_webhook_url: str = ""
) -> list[dict[str, Any]]:
    """合并内置通道与已保存的 Webhook / 群机器人通道。"""
    stored: dict[str, dict[str, Any]] = {}
    custom_channels: list[dict[str, Any]] = []
    if isinstance(raw, list):
        for item in raw:
            if not isinstance(item, dict):
                continue
            channel_type = item.get("type")
            channel_id = str(item.get("id") or "").strip()
            if channel_type in (CHANNEL_TYPE_PERSISTENT, CHANNEL_TYPE_WECOM):
                if channel_id in ("persistent", "wecom"):
                    stored[channel_id] = item
                continue
            if channel_type == CHANNEL_TYPE_WECOM_BOT:
                bot = _normalize_wecom_bot(item)
                if bot is not None:
                    custom_channels.append(bot)
                continue
            webhook = _normalize_webhook(item)
            if webhook is not None:
                custom_channels.append(webhook)

    channels: list[dict[str, Any]] = []
    for builtin in BUILTIN_CHANNELS:
        record = dict(builtin)
        default_enabled = bool(builtin.get("enabled", True))
        record["enabled"] = bool(
            stored.get(builtin["id"], {}).get("enabled", default_enabled)
        )
        channels.append(record)

    channels.extend(custom_channels)

    legacy = legacy_webhook_url.strip()
    if legacy and not any(item.get("url") == legacy for item in custom_channels):
        channels.append(
            {
                "id": "webhook_legacy",
                "type": CHANNEL_TYPE_WEBHOOK,
                "name": "企业微信群机器人",
                "enabled": True,
                "url": legacy,
                "method": "POST",
                "headers": "",
                "body": (
                    '{"msgtype":"text","text":{"content":'
                    '"{{title_json}}\\n{{message_json}}"}}'
                ),
            }
        )

    seen: set[str] = set()
    result: list[dict[str, Any]] = []
    for item in channels:
        channel_id = item["id"]
        while channel_id in seen:
            channel_id = "webhook_" + random_uuid_hex()[:8]
        item["id"] = channel_id
        seen.add(channel_id)
        result.append(item)
    return result


class HassBoxNotify:
    """单实例通知服务状态。"""

    def __init__(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        config: dict[str, Any],
    ) -> None:
        self.hass = hass
        self.entry = entry
        self.config = config
        self.data_client = HassBoxDataClient(hass, config)
        self.status: dict[str, Any] = {}
        self.last_error: str | None = None
        self.notification_unsub = None
        self._status_unsub = None
        self._pending_token = ""
        self.auto_forward = bool(
            entry.options.get(
                CONF_AUTO_FORWARD,
                entry.data.get(CONF_AUTO_FORWARD, True),
            )
        )
        # 内置「自动转发 Home Assistant 通知」的启停与全局开关保持一致
        items = config.get(CONF_NOTIFICATIONS)
        if isinstance(items, list):
            for item in items:
                if item.get("builtin") == BUILTIN_NOTIFICATION_AUTO_FORWARD:
                    item["enabled"] = self.auto_forward

    @property
    def token(self) -> str:
        return self.config.get(CONF_TOKEN, "")

    @property
    def service_id(self) -> str:
        return self.config.get(CONF_SERVICE_ID, "")

    def notifications(self) -> list[dict[str, Any]]:
        items = self.config.get(CONF_NOTIFICATIONS)
        return items if isinstance(items, list) else []

    def notifications_state(self) -> dict[str, Any]:
        items = self.notifications()
        return {
            "count": len(items),
            "items": [
                {**item, "code": public_notification_code(item.get("code"))}
                for item in items
            ],
            "groups": self.known_groups(),
        }

    def notification_groups(self) -> list[str]:
        items = self.config.get(CONF_GROUPS)
        if not isinstance(items, list):
            return []
        groups: list[str] = []
        for item in items:
            if not isinstance(item, str):
                continue
            text = item.strip()
            if text in groups:
                continue
            groups.append(text)
        return groups

    def known_groups(self) -> list[str]:
        """已保存的分组 + 通知里实际使用但尚未登记的分组。"""
        groups = self.notification_groups()
        for item in self.notifications():
            text = str(item.get("group") or "").strip()
            if text and text not in groups:
                groups.append(text)
        return groups

    async def async_create_group(self, name: str) -> dict[str, Any]:
        text = str(name or "").strip()
        if not text:
            raise ValueError("请填写分组名称")
        if len(text) > 32:
            raise ValueError("分组名称不能超过 32 个字符")
        groups = self.known_groups()
        if text not in groups:
            groups.append(text)
            self.config[CONF_GROUPS] = groups
            await self.async_save_config()
        return self.notifications_state()

    async def async_rename_group(
        self, old_name: str, new_name: str
    ) -> dict[str, Any]:
        old = str(old_name or "").strip()
        new = str(new_name or "").strip()
        if not new:
            raise ValueError("请填写分组名称")
        if len(new) > 32:
            raise ValueError("分组名称不能超过 32 个字符")
        groups = self.known_groups()
        if old and old not in groups:
            raise ValueError("分组不存在")
        if new != old and new in groups:
            raise ValueError("分组名称已存在")
        order: list[str] = []
        replaced = False
        for item in groups:
            if item == old and not replaced:
                order.append(new)
                replaced = True
            else:
                order.append(item)
        if not replaced:
            order.append(new)
        self.config[CONF_GROUPS] = order
        items = [dict(item) for item in self.notifications()]
        changed = False
        for item in items:
            if str(item.get("group") or "").strip() == old:
                item["group"] = new
                changed = True
        if changed:
            self.config[CONF_NOTIFICATIONS] = items
        await self.async_save_config()
        return self.notifications_state()

    async def async_reorder_groups(self, groups: list[str]) -> dict[str, Any]:
        existing = self.known_groups()
        ordered: list[str] = []
        for name in groups:
            text = str(name).strip()
            if len(text) > 32:
                continue
            if text == "":
                if "" not in ordered:
                    ordered.append("")
                continue
            if text in existing and text not in ordered:
                ordered.append(text)
        for name in existing:
            if name not in ordered:
                ordered.append(name)
        self.config[CONF_GROUPS] = ordered
        await self.async_save_config()
        return self.notifications_state()

    async def async_move_notification(
        self, notification_id: int, group: str, index: int | None = None
    ) -> dict[str, Any]:
        text = str(group or "").strip()
        if len(text) > 32:
            raise ValueError("分组名称不能超过 32 个字符")
        items = [dict(item) for item in self.notifications()]
        target = next(
            (
                item
                for item in items
                if int(item.get("id", 0)) == int(notification_id)
            ),
            None,
        )
        if target is None:
            raise ValueError("通知不存在")
        target["group"] = text
        items = [item for item in items if item is not target]
        members = [
            item
            for item in items
            if str(item.get("group") or "").strip() == text
        ]
        if index is not None and 0 <= index < len(members):
            position = next(
                i for i, item in enumerate(items) if item is members[index]
            )
        elif members:
            position = (
                next(
                    i
                    for i, item in enumerate(items)
                    if item is members[-1]
                )
                + 1
            )
        else:
            position = len(items)
        items.insert(position, target)
        self.config[CONF_NOTIFICATIONS] = items
        groups = self.notification_groups()
        if text and text not in groups:
            groups.append(text)
            self.config[CONF_GROUPS] = groups
        await self.async_save_config()
        return self.notifications_state()

    def channels(self) -> list[dict[str, Any]]:
        return normalize_channels(self.config.get(CONF_CHANNELS))

    def channels_state(self) -> dict[str, Any]:
        items = self.channels()
        return {"count": len(items), "items": items}

    def _resolve_channels(
        self, keys: list[str] | None, wecom: bool | None
    ) -> list[dict[str, Any]]:
        items = self.channels()
        if keys:
            selected: list[dict[str, Any]] = []
            for raw in keys:
                text = str(raw or "").strip()
                if not text:
                    continue
                matches = [
                    channel
                    for channel in items
                    if channel.get("id") == text or channel.get("name") == text
                ]
                if not matches:
                    matches = [
                        channel
                        for channel in items
                        if channel.get("type") == text
                    ]
                if not matches:
                    raise ValueError(f"通道不存在：{text}")
                for channel in matches:
                    # 已关闭的通道任何发送都不再经过
                    if not channel.get("enabled", True):
                        continue
                    if channel not in selected:
                        selected.append(channel)
            return selected

        selected = [channel for channel in items if channel.get("enabled", True)]
        if wecom is False:
            selected = [
                channel
                for channel in selected
                if channel.get("type") != CHANNEL_TYPE_WECOM
            ]
        return selected

    def _find_notification(self, key: Any) -> dict[str, Any] | None:
        items = [item for item in self.notifications() if item.get("enabled", True)]
        if key is None or key == "":
            return items[0] if items else None
        text = str(key)
        for item in items:
            if (
                str(item.get("id")) == text
                or item.get("name") == text
                or public_notification_code(item.get("code"))
                == public_notification_code(text)
            ):
                return item
        return None

    def state(self) -> dict[str, Any]:
        return {
            "configured": bool(self.token),
            "bound": bool(self.status.get("bound", False)),
            "serviceId": self.service_id,
            "homeUrl": self.status.get("homeUrl", ""),
            "corpName": self.status.get("corpName", ""),
            "agentId": self.status.get("agentId", 0),
            "authState": self.status.get("authState", "unbound"),
            "memberCount": self.status.get("memberCount", 0),
            "notificationCount": len(self.notifications()),
            "channelCount": len(self.channels()),
            "wechatBound": bool(self.status.get("wechatBound", False)),
            "validDate": self.status.get("validDate", ""),
            "expired": bool(self.status.get("expired", False)),
            "autoForward": self.auto_forward,
            "instanceId": self.config.get(CONF_INSTANCE_ID, ""),
            "instanceName": self.config.get(CONF_INSTANCE_NAME, ""),
            "lastError": self.last_error,
        }

    async def async_start(self) -> None:
        """启动定时状态刷新。"""
        await self.async_refresh_status()
        self._status_unsub = async_track_time_interval(
            self.hass,
            self.async_refresh_status,
            timedelta(minutes=30),
        )

    async def async_stop(self) -> None:
        if self._status_unsub is not None:
            self._status_unsub()
            self._status_unsub = None

    async def async_save_config(self) -> None:
        await async_save_to_store(self.hass, STORAGE_KEY, self.config)
        data = dict(self.entry.data)
        data.update(
            {
                CONF_TOKEN: self.token,
                CONF_SERVICE_ID: self.service_id,
                CONF_INSTANCE_ID: self.config.get(CONF_INSTANCE_ID, ""),
                CONF_INSTANCE_NAME: self.config.get(CONF_INSTANCE_NAME, ""),
            }
        )
        self.hass.config_entries.async_update_entry(self.entry, data=data)

    async def async_apply_entry(self) -> None:
        """把 config entry 的最新值同步到运行时，不触发重载。"""
        # token / 服务 ID 以运行时（存储文件）为准，
        # 避免旧配置条目覆盖重新绑定后的值。
        self.config[CONF_TOKEN] = self.config.get(CONF_TOKEN) or self.entry.data.get(
            CONF_TOKEN, ""
        )
        self.config[CONF_SERVICE_ID] = self.config.get(
            CONF_SERVICE_ID
        ) or self.entry.data.get(CONF_SERVICE_ID, "")
        self.config[CONF_INSTANCE_ID] = self.entry.data.get(CONF_INSTANCE_ID, "")
        self.config[CONF_INSTANCE_NAME] = self.entry.data.get(
            CONF_INSTANCE_NAME, "Home Assistant"
        )
        self.data_client.token = self.token
        self.data_client.config = self.config
        self.auto_forward = bool(
            self.entry.options.get(
                CONF_AUTO_FORWARD,
                self.entry.data.get(CONF_AUTO_FORWARD, True),
            )
        )

    async def async_refresh_status(self, now=None) -> None:
        if not self.token:
            self.status = {
                "configured": False,
                "bound": False,
                "serviceId": "",
                "homeUrl": "",
                "corpName": "",
                "agentId": 0,
                "authState": "unbound",
                "memberCount": 0,
                "wechatBound": False,
                "validDate": "",
                "expired": False,
            }
            self.last_error = None
            self.hass.bus.async_fire(EVENT_UPDATED, self.state())
            return

        result = await self.data_client.status()
        if result.get("errcode") not in (0, None):
            self.last_error = result.get("errmsg", "状态查询失败")
            if result.get("errcode") in (401, 426):
                self.status = {
                    "configured": True,
                    "bound": False,
                    "serviceId": self.service_id,
                    "homeUrl": "",
                    "corpName": "",
                    "agentId": 0,
                    "authState": "invalid",
                    "memberCount": 0,
                    "wechatBound": False,
                    "validDate": "",
                    "expired": False,
                }
            self.hass.bus.async_fire(EVENT_UPDATED, self.state())
            return

        self.last_error = None
        self.status = {
            "configured": bool(result.get("configured", True)),
            "bound": bool(result.get("bound", False)),
            "serviceId": result.get("serviceId", self.service_id),
            "homeUrl": result.get("homeUrl", ""),
            "corpName": result.get("corpName", ""),
            "agentId": result.get("agentId", 0),
            "authState": result.get("authState", "unbound"),
            "memberCount": result.get("memberCount", 0),
            "wechatBound": bool(result.get("wechatBound", False)),
            "validDate": result.get("validDate", ""),
            "expired": bool(result.get("expired", False)),
        }
        self.hass.bus.async_fire(EVENT_UPDATED, self.state())

    async def async_bind_qrcode(self) -> dict[str, Any]:
        result = await self.data_client.bind_qrcode()
        if result.get("errcode") not in (0, None):
            raise ValueError(result.get("errmsg", "生成绑定二维码失败"))
        pending = result.get("token")
        if pending:
            self._pending_token = pending
            self.data_client.token = pending
        elif self.token:
            self.data_client.token = self.token
        return result

    async def async_check_bind(self) -> dict[str, Any]:
        token = self._pending_token or self.token
        if not token:
            raise ValueError("请先获取绑定二维码")
        self.data_client.token = token
        result = await self.data_client.check_bind()
        if result.get("errcode") not in (0, None):
            raise ValueError(result.get("errmsg", "查询绑定状态失败"))
        if result.get("bound"):
            self.config[CONF_TOKEN] = result.get("token", "")
            self.config[CONF_SERVICE_ID] = result.get("serviceId", "")
            self._pending_token = ""
            self.data_client.token = self.token
            await self.async_save_config()
            await self.async_refresh_status()
        return result

    async def async_members(self) -> dict[str, Any]:
        result = await self.data_client.members()
        if result.get("errcode") not in (0, None):
            raise ValueError(result.get("errmsg", "获取成员列表失败"))
        return result

    async def async_set_member_state(self, user_id: str, state: int) -> dict[str, Any]:
        result = await self.data_client.set_member_state(user_id, state)
        if result.get("errcode") not in (0, None):
            raise ValueError(result.get("errmsg", "更新成员状态失败"))
        return result

    async def async_notifications(self) -> dict[str, Any]:
        return self.notifications_state()

    def _normalize_contents(self, payload: dict[str, Any]) -> list[dict[str, Any]]:
        """归一化多条消息内容。"""
        raw = payload.get("contents")
        contents: list[dict[str, Any]] = []
        if isinstance(raw, list):
            for item in raw:
                if not isinstance(item, dict):
                    continue
                contents.append(
                    {
                        "text": str(item.get("text") or ""),
                        "entities": [
                            {
                                "entityId": str(entity.get("entityId") or ""),
                                "field": str(entity.get("field") or ""),
                            }
                            for entity in item.get("entities") or []
                            if isinstance(entity, dict) and entity.get("entityId")
                        ],
                    }
                )
        if not contents:
            contents = [{"text": "", "entities": []}]
        return contents

    def _normalize_media_items(self, payload: dict[str, Any]) -> list[dict[str, Any]]:
        """归一化多条素材。"""
        raw = payload.get("mediaItems")
        items: list[dict[str, Any]] = []
        if isinstance(raw, list):
            for item in raw:
                if not isinstance(item, dict):
                    continue
                media_type = str(item.get("type") or "")
                source = str(item.get("source") or "")
                value = str(item.get("value") or "").strip()
                if (
                    media_type not in ("image", "video")
                    or source not in ("camera", "file", "url")
                    or not value
                ):
                    continue
                try:
                    duration = int(item.get("duration") or 5)
                except (ValueError, TypeError):
                    duration = 5
                items.append(
                    {
                        "type": media_type,
                        "source": source,
                        "value": value,
                        "duration": max(1, min(duration, 30)),
                    }
                )
        return items

    async def async_save_notification(self, payload: dict[str, Any]) -> dict[str, Any]:
        name = str(payload.get("name") or "").strip()
        if not name:
            raise ValueError("请填写通知名称")
        if len(name) > 64:
            raise ValueError("通知名称不能超过 64 个字符")

        notification_id = int(payload.get("notificationId") or 0)
        mode = "partial" if payload.get("mode") == "partial" else "all"
        trigger_mode = (
            "automation" if payload.get("triggerMode") == "automation" else "manual"
        )
        user_ids = (
            [str(item) for item in payload.get("userIds") or [] if item]
            if mode == "partial"
            else []
        )
        if mode == "partial" and not user_ids:
            raise ValueError("请选择至少一名接收人")

        known_channels = {str(item.get("id")) for item in self.channels()}
        channel_ids = [
            str(item)
            for item in payload.get("channels") or []
            if item and str(item) in known_channels
        ]

        items = [dict(item) for item in self.notifications()]
        for item in items:
            if item.get("name") == name and int(item.get("id", 0)) != notification_id:
                raise ValueError("通知名称已存在")

        existing_record = next(
            (
                item
                for item in items
                if int(item.get("id", 0)) == notification_id
            ),
            None,
        )
        builtin = (existing_record or {}).get("builtin")

        if builtin == BUILTIN_NOTIFICATION_AUTO_FORWARD:
            # 内置转发通知：不能把消息再发回侧边栏通道
            persistent_ids = {
                str(item.get("id"))
                for item in self.channels()
                if item.get("type") == CHANNEL_TYPE_PERSISTENT
            }
            channel_ids = [
                item for item in channel_ids if item not in persistent_ids
            ]

        contents = self._normalize_contents(payload)
        media_items = self._normalize_media_items(payload)

        record = {
            "id": notification_id,
            "code": public_notification_code(
                (existing_record or {}).get("code")
            )
            or generate_notification_code(),
            "name": name,
            "contents": contents,
            "mediaItems": media_items,
            "enabled": bool(payload.get("enabled", True)),
            "mode": mode,
            "channels": channel_ids,
            "userIds": user_ids,
            "triggerMode": trigger_mode,
            "group": str(payload.get("group") or "").strip()[:32],
        }
        if builtin:
            # 内置通知的标记不可被覆盖
            record["builtin"] = builtin
            record["triggerMode"] = "manual"
            # 卡片启停等同于自动转发开关
            self.auto_forward = record["enabled"]
            self.config[CONF_AUTO_FORWARD] = self.auto_forward

        if notification_id > 0:
            index = next(
                (
                    position
                    for position, item in enumerate(items)
                    if int(item.get("id", 0)) == notification_id
                ),
                -1,
            )
            if index < 0:
                raise ValueError("通知不存在")
            items[index] = record
        else:
            record["id"] = max([int(item.get("id", 0)) for item in items] + [0]) + 1
            items.append(record)

        self.config[CONF_NOTIFICATIONS] = items
        await self.async_save_config()
        self.hass.bus.async_fire(EVENT_UPDATED, self.state())
        return self.notifications_state()

    async def async_delete_notification(self, notification_id: int) -> dict[str, Any]:
        items: list[dict[str, Any]] = []
        for item in self.notifications():
            record = dict(item)
            if int(record.get("id", 0)) == int(notification_id):
                if record.get("builtin"):
                    raise ValueError("内置通知不可删除")
                continue
            items.append(record)
        self.config[CONF_NOTIFICATIONS] = items
        await self.async_save_config()
        self.hass.bus.async_fire(EVENT_UPDATED, self.state())
        return self.notifications_state()

    async def async_reorder_notifications(
        self, ordered_ids: list[int]
    ) -> dict[str, Any]:
        """按传入顺序重排通知卡片。"""
        items = [dict(item) for item in self.notifications()]
        by_id = {int(item.get("id", 0)): item for item in items}
        ordered: list[dict[str, Any]] = []
        for raw in ordered_ids:
            record = by_id.pop(int(raw), None)
            if record is not None:
                ordered.append(record)
        # 未包含在顺序里的（新增通知等）按原顺序补齐
        ordered.extend(
            item for item in items if int(item.get("id", 0)) in by_id
        )
        self.config[CONF_NOTIFICATIONS] = ordered
        await self.async_save_config()
        self.hass.bus.async_fire(EVENT_UPDATED, self.state())
        return self.notifications_state()

    async def async_unbind(self) -> dict[str, Any]:
        result = await self.data_client.unbind()
        if result.get("errcode") not in (0, None):
            raise ValueError(result.get("errmsg", "解除绑定失败"))
        await self.async_refresh_status()
        return result

    async def async_set_auto_forward(self, value: bool) -> None:
        self.auto_forward = bool(value)
        self.config[CONF_AUTO_FORWARD] = self.auto_forward
        # 与「自动转发 Home Assistant 通知」卡片的启停保持一致
        items = [dict(item) for item in self.notifications()]
        for item in items:
            if item.get("builtin") == BUILTIN_NOTIFICATION_AUTO_FORWARD:
                item["enabled"] = self.auto_forward
        self.config[CONF_NOTIFICATIONS] = items
        await async_save_to_store(self.hass, STORAGE_KEY, self.config)
        options = dict(self.entry.options)
        options[CONF_AUTO_FORWARD] = self.auto_forward
        self.hass.config_entries.async_update_entry(self.entry, options=options)

    def _build_webhook_record(
        self, payload: dict[str, Any], existing: dict[str, Any] | None
    ) -> dict[str, Any]:
        source = existing or {}

        def pick(key: str, default: str = "") -> str:
            value = payload.get(key)
            if value is None:
                value = source.get(key, default)
            return str(value or "").strip()

        name = pick("name")
        if not name:
            raise ValueError("请填写通道名称")
        if len(name) > 64:
            raise ValueError("通道名称不能超过 64 个字符")

        url = pick("url")
        if not url:
            raise ValueError("请填写 Webhook 地址")
        if not url.startswith(("http://", "https://")):
            raise ValueError("Webhook 地址需以 http:// 或 https:// 开头")

        method = pick("method", "POST").upper() or "POST"
        if method not in WEBHOOK_METHODS:
            raise ValueError("请求方式仅支持 POST、PUT、PATCH、GET")

        headers = pick("headers")
        if headers:
            try:
                parsed = json.loads(headers)
            except (ValueError, TypeError):
                parsed = None
            if not isinstance(parsed, dict):
                raise ValueError("请求头需为 JSON 对象")

        enabled_value = payload.get("enabled")
        enabled = (
            bool(enabled_value)
            if enabled_value is not None
            else bool(source.get("enabled", True))
        )

        return {
            "type": CHANNEL_TYPE_WEBHOOK,
            "name": name,
            "enabled": enabled,
            "url": url,
            "method": method,
            "headers": headers,
            "body": pick("body"),
        }

    def _build_wecom_bot_record(
        self, payload: dict[str, Any], existing: dict[str, Any] | None
    ) -> dict[str, Any]:
        source = existing or {}

        def pick(key: str, default: str = "") -> str:
            value = payload.get(key)
            if value is None:
                value = source.get(key, default)
            return str(value or "").strip()

        name = pick("name")
        if not name:
            raise ValueError("请填写通道名称")
        if len(name) > 64:
            raise ValueError("通道名称不能超过 64 个字符")

        url = pick("url")
        if not url:
            raise ValueError("请填写群机器人 Webhook 地址")
        if not url.startswith(("http://", "https://")):
            raise ValueError("Webhook 地址需以 http:// 或 https:// 开头")

        enabled_value = payload.get("enabled")
        enabled = (
            bool(enabled_value)
            if enabled_value is not None
            else bool(source.get("enabled", True))
        )

        return {
            "type": CHANNEL_TYPE_WECOM_BOT,
            "name": name,
            "enabled": enabled,
            "url": url,
        }

    def _validate_channel_names(self, items: list[dict[str, Any]]) -> None:
        seen: set[str] = set()
        for item in items:
            name = str(item.get("name") or "").strip()
            if name in seen:
                raise ValueError(f"通道名称已存在：{name}")
            seen.add(name)

    async def async_save_channel(self, payload: dict[str, Any]) -> dict[str, Any]:
        items = [dict(item) for item in self.channels()]
        channel_id = str(payload.get("id") or "").strip()
        channel_type = str(payload.get("type") or "").strip()
        enabled = payload.get("enabled")

        if channel_id:
            index = next(
                (
                    position
                    for position, item in enumerate(items)
                    if item.get("id") == channel_id
                ),
                -1,
            )
            if index < 0:
                raise ValueError("通道不存在")
            existing = items[index]
            if existing.get("builtin"):
                if enabled is None:
                    raise ValueError("内置通道只支持启用设置")
                existing["enabled"] = bool(enabled)
                items[index] = existing
            elif existing.get("type") == CHANNEL_TYPE_WEBHOOK:
                record = self._build_webhook_record(payload, existing)
                record["id"] = channel_id
                items[index] = record
            elif existing.get("type") == CHANNEL_TYPE_WECOM_BOT:
                record = self._build_wecom_bot_record(payload, existing)
                record["id"] = channel_id
                items[index] = record
            else:
                raise ValueError("不支持的通道类型")
        else:
            if channel_type not in (
                CHANNEL_TYPE_WEBHOOK,
                CHANNEL_TYPE_WECOM_BOT,
            ):
                raise ValueError("只能新增 Webhook 或企业微信群机器人通道")
            if channel_type == CHANNEL_TYPE_WECOM_BOT:
                record = self._build_wecom_bot_record(payload, None)
                record["id"] = "wecom_bot_" + random_uuid_hex()[:8]
            else:
                record = self._build_webhook_record(payload, None)
                record["id"] = "webhook_" + random_uuid_hex()[:8]
            items.append(record)

        self._validate_channel_names(items)
        self.config[CONF_CHANNELS] = items
        await self.async_save_config()
        self.hass.bus.async_fire(EVENT_UPDATED, self.state())
        return self.channels_state()

    async def async_delete_channel(self, channel_id: str) -> dict[str, Any]:
        items = [dict(item) for item in self.channels()]
        target = next(
            (item for item in items if item.get("id") == channel_id), None
        )
        if target is None:
            raise ValueError("通道不存在")
        if target.get("builtin"):
            raise ValueError("内置通道不能删除")
        self.config[CONF_CHANNELS] = [
            item for item in items if item.get("id") != channel_id
        ]
        # 同步清理通知里对该通道的引用，避免残留无效通道
        notifications = []
        for item in self.notifications():
            record = dict(item)
            channels = record.get("channels")
            if isinstance(channels, list) and channel_id in channels:
                record["channels"] = [
                    value for value in channels if value != channel_id
                ]
            notifications.append(record)
        self.config[CONF_NOTIFICATIONS] = notifications
        await self.async_save_config()
        self.hass.bus.async_fire(EVENT_UPDATED, self.state())
        return self.channels_state()

    def _render_template(self, value: Any) -> str:
        """渲染标题/内容中的模板（支持 {{ states('sensor.x') }} 等写法）。"""
        text = str(value or "")
        if "{{" not in text and "{%" not in text:
            return text
        try:
            return str(
                Template(text, self.hass).async_render(parse_result=False) or ""
            )
        except TemplateError as err:
            raise ValueError(f"消息模板渲染失败：{err}") from err

    def _send_persistent(
        self, channel: dict[str, Any], data: dict[str, Any]
    ) -> dict[str, Any]:
        title = str(
            data.get("recordTitle") or data.get("title") or "HassBox 通知"
        )
        message = str(data.get("message") or "")
        notification_id = "hassbox_notify_" + random_uuid_hex()
        persistent_notification.create(
            self.hass,
            message,
            title=title,
            notification_id=notification_id,
        )
        return {
            "id": channel.get("id", "persistent"),
            "type": CHANNEL_TYPE_PERSISTENT,
            "name": channel.get("name", "Home Assistant 通知"),
            "ok": True,
            "errcode": 0,
            "errmsg": "",
        }

    async def _send_wecom(
        self,
        channel: dict[str, Any],
        data: dict[str, Any],
        time: str | None = None,
    ) -> dict[str, Any]:
        name = str(channel.get("name") or "HassBox 通知")
        if not self.token:
            persistent_notification.create(
                self.hass,
                "请先在「HassBox 通知」面板开通通知服务并绑定企业微信。",
                title="HassBox 通知尚未开通",
                notification_id="hassbox_notify_unconfigured",
            )
            return {
                "id": channel.get("id", "wecom"),
                "type": CHANNEL_TYPE_WECOM,
                "name": name,
                "ok": False,
                "errcode": 401,
                "errmsg": "通知服务尚未开通",
            }

        payload = dict(data)
        payload["wecom"] = True
        # 仅 Home Assistant 通知通道使用标题，其他通道不发送标题
        payload["title"] = ""
        result = await self.data_client.send(payload, time=time)
        errcode = result.get("errcode")
        ok = errcode in (0, None)
        if errcode in (401, 426):
            await self.async_refresh_status()
        return {
            "id": channel.get("id", "wecom"),
            "type": CHANNEL_TYPE_WECOM,
            "name": name,
            "ok": ok,
            "errcode": errcode if errcode is not None else 0,
            "errmsg": "" if ok else str(result.get("errmsg") or "发送失败"),
        }

    async def async_dispatch(
        self,
        data: dict[str, Any],
        targets: list[dict[str, Any]],
        time: str | None = None,
        record: bool = True,
    ) -> dict[str, Any]:
        results: list[dict[str, Any]] = []
        # 仅 Home Assistant 通知通道使用标题，其他通道只发送消息内容
        dispatch_data = dict(data)
        dispatch_data.setdefault(
            "recordTitle", str(data.get("title") or "")
        )
        dispatch_data["title"] = ""
        for channel in targets:
            channel_type = channel.get("type")
            if channel_type == CHANNEL_TYPE_PERSISTENT:
                results.append(self._send_persistent(channel, dispatch_data))
            elif channel_type == CHANNEL_TYPE_WECOM:
                results.append(
                    await self._send_wecom(channel, dispatch_data, time)
                )
            elif channel_type == CHANNEL_TYPE_WECOM_BOT:
                results.append(
                    await self.data_client.send_wecom_bot(
                        channel, dispatch_data, time
                    )
                )
            elif channel_type == CHANNEL_TYPE_WEBHOOK:
                results.append(
                    await self.data_client.send_webhook(
                        channel, dispatch_data, time
                    )
                )

        failed = [item for item in results if not item.get("ok")]
        errmsg = "；".join(
            str(item.get("errmsg"))
            for item in failed
            if item.get("errmsg")
        )
        response = {
            "errcode": 0 if results and not failed else 1,
            "errmsg": errmsg,
            "results": results,
        }
        if record:
            await self.async_append_record(data, response)
        return response

    def records(self) -> list[dict[str, Any]]:
        items = self.config.get(CONF_RECORDS)
        return items if isinstance(items, list) else []

    def records_state(self, limit: int = 0, offset: int = 0) -> dict[str, Any]:
        items = list(reversed(self.records()))
        total = len(items)
        offset = max(0, offset)
        if limit > 0:
            items = items[offset : offset + limit]
        elif offset:
            items = items[offset:]
        return {"count": total, "items": items}

    async def async_clear_records(self) -> dict[str, Any]:
        """清空所有发送记录。"""
        self.config[CONF_RECORDS] = []
        await self.async_save_config()
        return self.records_state()

    async def async_append_record(
        self, data: dict[str, Any], response: dict[str, Any]
    ) -> None:
        """记录一次发送（含通道结果），最多保留 MAX_SEND_RECORDS 条。"""
        results = [
            {
                "name": str(item.get("name") or item.get("id") or ""),
                "type": str(item.get("type") or ""),
                "ok": bool(item.get("ok")),
                "errmsg": str(item.get("errmsg") or ""),
            }
            for item in response.get("results") or []
        ]
        record = {
            "id": random_uuid_hex(),
            "time": dt_util.now().strftime("%Y-%m-%d %H:%M:%S"),
            "title": str(
                data.get("recordTitle") or data.get("title") or ""
            ),
            "message": str(data.get("message") or ""),
            "ok": bool(results) and all(item["ok"] for item in results),
            "results": results,
        }
        items = [dict(item) for item in self.records()]
        items.append(record)
        self.config[CONF_RECORDS] = items[-MAX_SEND_RECORDS:]
        await self.async_save_config()

    async def async_send(
        self,
        data: dict[str, Any],
        channels: list[str] | None = None,
        wecom: bool | None = None,
    ) -> dict[str, Any]:
        payload = dict(data)
        key = payload.pop("notification", None)
        payload.pop("channels", None)
        payload.pop("wecom", None)
        payload.pop("wechat", None)

        notification = None
        if key not in (None, ""):
            notification = self._find_notification(key)
            if notification is None:
                raise ValueError("通知不存在或已停用")
        notification_channels: list[str] = []
        if notification is not None:
            if not payload.get("message"):
                payload["message"] = "\n\n".join(
                    self._notification_texts(notification)
                )
            if notification.get("mode") == "partial":
                payload["userIds"] = list(notification.get("userIds") or [])
            notification_channels = [
                str(item)
                for item in notification.get("channels") or []
                if item
            ]

        # Home Assistant 通知通道与发送记录使用通知标题，其他通道只发送消息内容
        record_title = str(payload.get("title") or "").strip()
        if notification is not None:
            record_title = str(notification.get("name") or record_title)
        payload["recordTitle"] = record_title
        payload["title"] = ""
        payload["message"] = self._render_template(payload.get("message"))

        if notification_channels:
            targets = [
                channel
                for channel in self.channels()
                if str(channel.get("id")) in notification_channels
                and channel.get("enabled", True)
            ]
            if not targets:
                raise ValueError("通知配置的推送通道均不可用")
        else:
            targets = self._resolve_channels(channels, wecom)
        if not targets:
            raise ValueError("没有可用的发送通道")

        media_list = self._notification_media(notification)
        has_text = bool(payload.get("message"))
        if media_list and not has_text:
            response: dict[str, Any] = {
                "errcode": 0,
                "errmsg": "",
                "results": [],
            }
        else:
            response = await self.async_dispatch(payload, targets, record=False)

        if media_list:
            media_results: list[dict[str, Any]] = []
            for media in media_list:
                try:
                    media_results.extend(
                        await self._dispatch_media(payload, targets, media)
                    )
                except Exception as err:  # noqa: BLE001
                    media_results.append(
                        {
                            "id": "media",
                            "type": media["type"],
                            "name": "消息素材",
                            "ok": False,
                            "errcode": 1,
                            "errmsg": str(err),
                        }
                    )
            response["results"] = list(response.get("results") or []) + list(
                media_results
            )
            failed = [
                item for item in response["results"] if not item.get("ok")
            ]
            response["errcode"] = (
                0
                if response["results"] and not failed
                else 1
            )
            response["errmsg"] = "；".join(
                str(item.get("errmsg"))
                for item in failed
                if item.get("errmsg")
            )
            if not response["results"]:
                raise ValueError("没有可发送该素材的通道")

        await self.async_append_record(payload, response)
        return response

    def _notification_texts(self, notification: dict[str, Any]) -> list[str]:
        """读取通知配置的多条消息内容。"""
        contents = notification.get("contents")
        if not isinstance(contents, list):
            return []
        return [
            str(item.get("text") or "")
            for item in contents
            if isinstance(item, dict) and str(item.get("text") or "").strip()
        ]

    def _notification_media(
        self, notification: dict[str, Any] | None
    ) -> list[dict[str, Any]]:
        """读取通知配置的素材列表；未配置返回空列表。"""
        if not notification:
            return []
        raw = notification.get("mediaItems")
        items: list[dict[str, Any]] = []
        if not isinstance(raw, list):
            return items
        for item in raw:
            if not isinstance(item, dict):
                continue
            media_type = str(item.get("type") or "")
            source = str(item.get("source") or "")
            value = str(item.get("value") or "").strip()
            if (
                media_type not in ("image", "video")
                or source not in ("camera", "file", "url")
                or not value
            ):
                continue
            try:
                duration = int(item.get("duration") or 5)
            except (ValueError, TypeError):
                duration = 5
            items.append(
                {
                    "type": media_type,
                    "source": source,
                    "value": value,
                    "duration": max(1, min(duration, 30)),
                }
            )
        return items

    async def _dispatch_media(
        self,
        payload: dict[str, Any],
        targets: list[dict[str, Any]],
        media: dict[str, Any],
    ) -> list[dict[str, Any]]:
        """按通道发送图片/视频；加载失败时整次素材失败。"""
        media_targets = [
            channel
            for channel in targets
            if channel.get("type") == CHANNEL_TYPE_WECOM
            or (
                channel.get("type") == CHANNEL_TYPE_WECOM_BOT
                and media["type"] == "image"
            )
        ]
        if not media_targets:
            return []

        content, content_type, filename = await self._load_media(media)
        limit = (
            2 * 1024 * 1024
            if media["type"] == "image"
            else 10 * 1024 * 1024
        )
        if len(content) > limit:
            label = "图片" if media["type"] == "image" else "视频"
            raise ValueError(
                f"{label}超过 {2 if media['type'] == 'image' else 10}MB，无法发送"
            )

        results: list[dict[str, Any]] = []
        wecom_targets = [
            item
            for item in media_targets
            if item.get("type") == CHANNEL_TYPE_WECOM
        ]
        if wecom_targets:
            token_result = await self.data_client.corp_token()
            access_token = (
                token_result.get("accessToken")
                if token_result.get("errcode") in (0, None)
                else None
            )
            if not access_token:
                raise ValueError(
                    token_result.get("errmsg") or "获取企业微信凭证失败"
                )
            media_id = await async_upload_media(
                self.hass,
                access_token,
                media["type"],
                content,
                filename,
                content_type,
            )
            media_payload: dict[str, Any] = {
                "title": "",
                "message": "",
                "type": media["type"],
                "mediaId": media_id,
            }
            if payload.get("userIds"):
                media_payload["userIds"] = payload["userIds"]
            for channel in wecom_targets:
                results.append(await self._send_wecom(channel, media_payload))

        bot_targets = [
            item
            for item in media_targets
            if item.get("type") == CHANNEL_TYPE_WECOM_BOT
        ]
        if bot_targets:
            image = (
                f"data:{content_type or 'image/jpeg'};base64,"
                f"{base64.b64encode(content).decode()}"
            )
            for channel in bot_targets:
                results.append(
                    await self.data_client.send_wecom_bot(
                        channel,
                        {
                            "title": "",
                            "message": "",
                            "type": "image",
                            "image": image,
                        },
                    )
                )
        return results

    async def _load_media(
        self, media: dict[str, Any]
    ) -> tuple[bytes, str, str]:
        """加载素材，返回 (内容, Content-Type, 文件名)。"""
        source = media["source"]
        value = media["value"]
        kind = media["type"]
        if source == "camera":
            if kind == "image":
                from homeassistant.components import camera

                image = await camera.async_get_image(self.hass, value)
                content_type = image.content_type or "image/jpeg"
                ext = mimetypes.guess_extension(content_type) or ".jpg"
                return image.content, content_type, f"hassbox-snapshot{ext}"
            return await self._record_camera(value, media["duration"])
        if source == "url":
            return await self._download_media(value, kind)
        return self._read_local_media(value, kind)

    async def _record_camera(
        self, entity_id: str, duration: int
    ) -> tuple[bytes, str, str]:
        """调用 camera.record 录制 MP4。"""
        directory = self.hass.config.path(".storage")
        fd, path = tempfile.mkstemp(suffix=".mp4", dir=directory)
        os.close(fd)
        try:
            await self.hass.services.async_call(
                "camera",
                "record",
                {
                    "entity_id": entity_id,
                    "filename": path,
                    "duration": duration,
                },
                blocking=True,
            )
            content = Path(path).read_bytes()
        except FileNotFoundError as err:
            raise ValueError("摄像头未生成视频，请确认支持录像") from err
        finally:
            if os.path.exists(path):
                os.unlink(path)
        return content, "video/mp4", "hassbox-clip.mp4"

    def _read_local_media(
        self, value: str, kind: str
    ) -> tuple[bytes, str, str]:
        """读取 /local、/config、/media 下的文件。"""
        path = value.strip()
        config_dir = Path(self.hass.config.config_dir).resolve()
        media_root = Path(self.hass.config.path("media")).resolve()
        if path.startswith("/local/"):
            target = config_dir / "www" / path[len("/local/") :]
        elif path.startswith("/config/"):
            target = config_dir / path[len("/config/") :]
        elif path.startswith("/media/"):
            target = media_root / path[len("/media/") :]
        else:
            target = Path(path)
        target = target.resolve()
        if not any(
            target == root or root in target.parents
            for root in (config_dir, media_root)
        ):
            raise ValueError("素材路径必须在 config 或 media 目录内")
        if not target.is_file():
            raise ValueError(f"素材文件不存在：{value}")
        content = target.read_bytes()
        content_type = mimetypes.guess_type(target.name)[0] or (
            "image/jpeg" if kind == "image" else "video/mp4"
        )
        return content, content_type, target.name

    async def _download_media(
        self, url: str, kind: str
    ) -> tuple[bytes, str, str]:
        """下载远程素材，限制 10MB。"""
        session = async_get_clientsession(self.hass)
        async with session.get(url, timeout=30) as response:
            if response.status != 200:
                raise ValueError(f"下载素材失败：HTTP {response.status}")
            content = await response.content.read(10 * 1024 * 1024 + 1)
            content_type = (
                response.headers.get("Content-Type")
                or ("image/jpeg" if kind == "image" else "video/mp4")
            )
        ext = mimetypes.guess_extension(content_type.split(";")[0]) or (
            ".jpg" if kind == "image" else ".mp4"
        )
        return content, content_type, f"hassbox-media{ext}"

    async def async_send_test(
        self,
        channels: list[str] | None = None,
        test_type: str | None = None,
        image: str | None = None,
        video: str | None = None,
    ) -> dict[str, Any]:
        data: dict[str, Any] = {
            "title": "HassBox 通知测试",
            "message": "如果你收到这条消息，说明 HassBox 通知已配置成功。",
        }
        if test_type == "video":
            # 视频测试只发视频本体，不带标题和描述
            data["title"] = ""
            data["message"] = ""
        targets = self._resolve_channels(channels, None)
        bot_image = test_type == "image" and any(
            item.get("type") == CHANNEL_TYPE_WECOM_BOT for item in targets
        )
        payload = image if test_type == "image" else video
        if bot_image and image:
            # 群机器人图片使用 base64 直传
            data["type"] = "image"
            data["image"] = image
        elif test_type in ("image", "video") and payload:
            token_result = await self.data_client.corp_token()
            access_token = (
                token_result.get("accessToken")
                if token_result.get("errcode") in (0, None)
                else None
            )
            if not access_token:
                raise ValueError(
                    token_result.get("errmsg") or "获取企业微信凭证失败"
                )
            raw = payload.split(",", 1)[-1] if "," in payload else payload
            try:
                content = base64.b64decode(raw)
            except Exception as err:  # noqa: BLE001
                raise ValueError("测试素材解析失败") from err
            is_image = test_type == "image"
            if is_image and len(content) > 2 * 1024 * 1024:
                raise ValueError("图片不能超过 2MB")
            media_id = await async_upload_media(
                self.hass,
                access_token,
                test_type,
                content,
                "hassbox-test.png" if is_image else "hassbox-test.mp4",
                "image/png" if is_image else "video/mp4",
            )
            data["type"] = test_type
            data["mediaId"] = media_id
        return await self.async_send(data, channels=channels)

    async def async_handle_notification(self, type: str, dist: dict) -> None:
        if type != "added":
            return

        builtin = next(
            (
                item
                for item in self.notifications()
                if item.get("builtin") == BUILTIN_NOTIFICATION_AUTO_FORWARD
            ),
            None,
        )
        if builtin is None or not builtin.get("enabled", True):
            return

        selected = {
            str(item) for item in builtin.get("channels") or [] if item
        }
        targets = [
            channel
            for channel in self.channels()
            if channel.get("enabled", True)
            and channel.get("type") != CHANNEL_TYPE_PERSISTENT
            and (not selected or str(channel.get("id")) in selected)
        ]
        if not targets:
            return

        for notification_id, notification in dist.items():
            # 通过 HassBox 通知发到侧边栏通知的消息不再转发，避免循环
            if notification_id.startswith("hassbox_notify"):
                continue
            time = None
            created_at = notification.get("created_at")
            if created_at:
                try:
                    time = as_local(created_at).strftime("%Y-%m-%d %H:%M:%S")
                except (ValueError, TypeError):
                    time = None
            payload: dict[str, Any] = {
                "title": notification.get("title") or "",
                "message": notification.get("message") or "",
            }
            if builtin.get("mode") == "partial":
                payload["userIds"] = list(builtin.get("userIds") or [])
            try:
                await self.async_dispatch(payload, targets, time=time)
            except Exception as error:  # noqa: BLE001
                _LOGGER.warning(
                    "HassBox 自动转发失败 %s: %s", notification_id, error
                )
