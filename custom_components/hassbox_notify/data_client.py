"""HassBox 通知服务端 HTTP 客户端。"""

from __future__ import annotations

import base64
import datetime
import hashlib
import json
import logging

from aiohttp import ClientTimeout
from homeassistant.components import persistent_notification
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.util.uuid import random_uuid_hex

_LOGGER = logging.getLogger(__name__)

BASE_URL = "https://hassbox.cn/api/public/"
APP_ID = "gh_07ec63f43481"


class HassBoxDataClient:
    """封装 notify 相关接口。"""

    def __init__(self, hass: HomeAssistant, config: dict | None = None) -> None:
        self.hass = hass
        self.session = async_get_clientsession(hass, False)
        self.config = config or {}
        self.token = self.config.get("token", "")

    async def __fetch(self, api: str, data: dict) -> dict:
        payload = dict(data)
        payload["appId"] = APP_ID
        try:
            async with self.session.post(BASE_URL + api, json=payload) as response:
                return await response.json()
        except Exception as error:  # noqa: BLE001
            _LOGGER.warning("HassBox 接口请求失败 %s: %s", api, error)
            return {"errcode": 500, "errmsg": "无法连接 HassBox 服务，请稍后重试"}

    async def bind_qrcode(self) -> dict:
        return await self.__fetch("notify/wecom/qrcode", {"token": self.token})

    async def check_bind(self) -> dict:
        return await self.__fetch("notify/wecom/checkState", {"token": self.token})

    async def status(self) -> dict:
        return await self.__fetch("notify/wecom/status", {"token": self.token})

    async def members(self) -> dict:
        return await self.__fetch("notify/wecom/members", {"token": self.token})

    async def corp_token(self) -> dict:
        return await self.__fetch("notify/wecom/corpToken", {"token": self.token})

    async def set_member_state(self, user_id: str, state: int) -> dict:
        return await self.__fetch(
            "notify/wecom/member/state",
            {"token": self.token, "userId": user_id, "state": state},
        )

    async def unbind(self) -> dict:
        return await self.__fetch("notify/wecom/unbind", {"token": self.token})

    async def send(
        self,
        data: dict,
        time: str | None = None,
    ) -> dict:
        if not time:
            time = datetime.datetime.strftime(datetime.datetime.now(), "%Y-%m-%d %H:%M:%S")

        result = await self.__fetch(
            "notify/send",
            {"data": data, "time": time, "token": self.token},
        )

        if result.get("errcode") == 401:
            self.show_notification_errmsg(
                data, time, result.get("errmsg", "请重新绑定企业微信")
            )
        elif result.get("errcode") not in (0, None):
            self.show_notification_errmsg(
                data, time, result.get("errmsg", "发送失败")
            )

        for item in result.get("wecomBatch", []) or []:
            if item.get("errcode") not in (0, None) and item.get("errmsg"):
                self.show_notification_errmsg(data, time, item["errmsg"])

        return result

    async def send_webhook(
        self,
        channel: dict,
        data: dict,
        time: str | None = None,
    ) -> dict:
        """向自定义 Webhook 通道发送消息。"""
        channel_id = str(channel.get("id") or "")
        name = str(channel.get("name") or "Webhook")
        result = {
            "id": channel_id,
            "type": "webhook",
            "name": name,
            "ok": False,
            "errcode": 1,
            "errmsg": "",
        }

        url = str(channel.get("url") or "").strip()
        if not url:
            result["errmsg"] = "未配置 Webhook 地址"
            return result

        if not time:
            time = datetime.datetime.strftime(datetime.datetime.now(), "%Y-%m-%d %H:%M:%S")

        title = str(data.get("title") or "")
        message = str(data.get("message") or "")
        instance = str(self.config.get("instance_name") or "Home Assistant")
        method = str(channel.get("method") or "POST").upper()

        headers: dict[str, str] = {}
        raw_headers = str(channel.get("headers") or "").strip()
        if raw_headers:
            try:
                parsed = json.loads(raw_headers)
            except (ValueError, TypeError):
                parsed = None
            if not isinstance(parsed, dict):
                result["errmsg"] = "请求头格式错误，请填写 JSON 对象"
                return result
            headers = {str(key): str(value) for key, value in parsed.items()}
        headers.setdefault("Content-Type", "application/json")

        body_template = str(channel.get("body") or "").strip()
        if body_template:
            values = {
                "title": title,
                "message": message,
                "time": time,
                "instance": instance,
                "title_json": json.dumps(title, ensure_ascii=False)[1:-1],
                "message_json": json.dumps(message, ensure_ascii=False)[1:-1],
                "time_json": json.dumps(time, ensure_ascii=False)[1:-1],
                "instance_json": json.dumps(instance, ensure_ascii=False)[1:-1],
            }
            body = body_template
            for key, value in values.items():
                body = body.replace("{{" + key + "}}", value)
        else:
            body = json.dumps(
                {
                    "title": title,
                    "message": message,
                    "time": time,
                    "instance": instance,
                    "source": "hassbox_notify",
                },
                ensure_ascii=False,
            )

        try:
            async with self.session.request(
                method,
                url,
                data=body.encode("utf-8") if body else None,
                headers=headers,
                timeout=ClientTimeout(total=15),
            ) as response:
                status = response.status
                text = await response.text()
        except Exception as error:  # noqa: BLE001
            _LOGGER.warning("HassBox Webhook 发送失败 %s: %s", name, error)
            result["errmsg"] = f"Webhook 请求失败：{error}"
            return result

        if not 200 <= status < 300:
            result["errcode"] = status
            result["errmsg"] = f"Webhook 返回 HTTP {status}: {text[:200]}"
            return result

        try:
            response_data = json.loads(text)
        except (ValueError, TypeError):
            response_data = None
        if isinstance(response_data, dict):
            errcode = response_data.get("errcode")
            if errcode not in (None, 0):
                result["errcode"] = errcode if isinstance(errcode, int) else 1
                result["errmsg"] = str(
                    response_data.get("errmsg")
                    or response_data.get("message")
                    or "Webhook 返回失败"
                )
                return result

        result["ok"] = True
        result["errcode"] = 0
        return result

    async def send_wecom_bot(
        self,
        channel: dict,
        data: dict,
        time: str | None = None,
    ) -> dict:
        """通过企业微信群机器人 Webhook 发送消息。"""
        channel_id = str(channel.get("id") or "")
        name = str(channel.get("name") or "企业微信群机器人")
        result = {
            "id": channel_id,
            "type": "wecom_bot",
            "name": name,
            "ok": False,
            "errcode": 1,
            "errmsg": "",
        }

        url = str(channel.get("url") or "").strip()
        if not url:
            result["errmsg"] = "未配置群机器人 Webhook 地址"
            return result

        image = str(data.get("image") or "").strip()
        if data.get("type") == "image" and image:
            # 群机器人图片：base64（去掉 data URL 前缀）+ 原始字节 md5，上限 2MB
            raw = image.split(",", 1)[-1] if "," in image else image
            try:
                blob = base64.b64decode(raw)
            except Exception:  # noqa: BLE001
                result["errmsg"] = "图片内容解析失败"
                return result
            if len(blob) > 2 * 1024 * 1024:
                result["errmsg"] = "群机器人图片不能超过 2MB"
                return result
            payload = {
                "msgtype": "image",
                "image": {
                    "base64": raw,
                    "md5": hashlib.md5(blob).hexdigest(),
                },
            }
        else:
            message = str(data.get("message") or "").strip()

            lines: list[str] = []
            if message:
                lines.append(message)
            if not lines:
                lines.append("（空通知）")
            content = "\n".join(lines)[:4000]

            # 群机器人的 markdown 消息在微信侧不兼容，统一使用 text
            payload = {"msgtype": "text", "text": {"content": content}}

        try:
            async with self.session.post(
                url,
                json=payload,
                timeout=ClientTimeout(total=15),
            ) as response:
                status = response.status
                text = await response.text()
        except Exception as error:  # noqa: BLE001
            _LOGGER.warning("HassBox 群机器人发送失败 %s: %s", name, error)
            result["errmsg"] = f"群机器人请求失败：{error}"
            return result

        if not 200 <= status < 300:
            result["errcode"] = status
            result["errmsg"] = f"群机器人返回 HTTP {status}: {text[:200]}"
            return result

        try:
            response_data = json.loads(text)
        except (ValueError, TypeError):
            response_data = None

        if isinstance(response_data, dict):
            errcode = response_data.get("errcode")
            if errcode not in (None, 0):
                result["errcode"] = errcode if isinstance(errcode, int) else 1
                result["errmsg"] = str(
                    response_data.get("errmsg") or "群机器人返回失败"
                )
                return result
        elif not text.strip():
            result["errcode"] = 1
            result["errmsg"] = "群机器人返回内容为空"
            return result

        result["ok"] = True
        result["errcode"] = 0
        return result

    def show_notification_errmsg(self, data: dict, time: str, errmsg: str) -> None:
        notification_id = "hassbox_notify_" + random_uuid_hex()
        notification_string = ""
        if data.get("title"):
            notification_string += "通知标题：<br />" + data["title"] + "<br /><br />"
        if data.get("message"):
            notification_string += "通知内容：<br />" + data["message"] + "<br /><br />"
        notification_string += "通知时间：" + time
        error_message = (
            "错误信息："
            + errmsg
            + "<br /><details><summary>查看通知</summary><br />"
            + notification_string
            + "</details>"
        )

        persistent_notification.create(
            self.hass,
            error_message,
            title="HassBox 通知发送失败",
            notification_id=notification_id,
        )
