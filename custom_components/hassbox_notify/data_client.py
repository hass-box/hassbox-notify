
import datetime

from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.components import persistent_notification
from homeassistant.util.uuid import random_uuid_hex

from .utils.store import async_save_to_store

base_url = "https://hassbox.cn/api/public/"
app_id = "gh_07ec63f43481"


class HassBoxDataClient:
    hass = None
    session = None
    token = None

    forward_error_errmsg = ""

    def __init__(self, hass, config=None):
        self.hass = hass
        self.session = async_get_clientsession(hass, False)
        if config is not None:
            if "token" in config:
                self.token = config["token"]

    async def __fetch(self, api, data, header=None):
        data["appId"] = app_id
        async with self.session.post(base_url + api, json=data) as response:
            result = await response.json()
            return result

    async def get_qrcode(self):
        poat_data = {"token": self.token}
        result = await self.__fetch("notify/getQRCode", poat_data)
        if "token" in result:
            self.token = result["token"]
        return result

    async def check_state(self):
        post_data = {"token": self.token}
        result = await self.__fetch("notify/checkState", post_data)
        if "token" in result:
            self.token = result["token"]
            self.serviceId = result["serviceId"]
            await async_save_to_store(
                self.hass, "hassbox_notify.config", {
                    "token": result["token"],
                    "service_id": result["serviceId"]
                }
            )
            return {"errcode": 0}
        else:
            return {"errcode": 1, "errmsg": result["errmsg"]}

    async def forward(self, notification_id, notification):
        message = None
        if notification['title']:
            message = notification['title']
        else:
            message = notification['message']

        if message is None:
            return

        result = await self.send({"wechat": True, "message": message[:20]}, True)
        if result['errcode'] != 0:
            error_message = "转发标题： " + message + "\n错误信息：" + result['errmsg'] + "\n发生时间：" + notification['created_at'].strftime("%Y-%m-%d %H:%M:%S") + "<details><summary>点击查看通知详情</summary>通知标题：" + notification['title'] + "\n通知内容：" + notification['message'] + "</details>"
            self.forward_error_errmsg = error_message + "\n\n --- \n\n" + self.forward_error_errmsg
            persistent_notification.create(
                self.hass, self.forward_error_errmsg, title="HassBox 微信通知转发失败", notification_id="hassbox_notify_forward_error"
            )

    async def send(self, data, forward=False):
        time = datetime.datetime.strftime(datetime.datetime.now(), "%Y-%m-%d %H:%M:%S")
        post_data = {
            "data": data,
            "time": time,
            "token": self.token,
        }
        result = await self.__fetch("notify/send", post_data)

        if result['errcode'] == 401:
            await async_save_to_store(self.hass, "hassbox_notify.config", {})
            self.show_notification(data, time, result["errmsg"])
        if result['errcode'] != 0:
            return result

        if "wechat" in result:
            if result["wechat"]["errcode"] != 0 and forward:
                return result["wechat"]
            if "errmsg" in result["wechat"]:
                self.show_notification(data, time, result["wechat"]["errmsg"])

        if "sms" in result:
            for item in result["sms"]:
                if "errmsg" in item:
                    self.show_notification(data, time, item["errmsg"])

        if "voice" in result:
            for item in result["voice"]:
                if "errmsg" in item:
                    self.show_notification(data, time, item["errmsg"])

        return result

    def show_notification(self, data, time, errmsg):
        notification_id = "hassbox_notify_" + random_uuid_hex()
        message = "错误信息：" + errmsg + "\n通知内容：" + data["message"] + "\n发生时间：" + time
        persistent_notification.create(
            self.hass, message, title="HassBox 微信通知发送失败", notification_id=notification_id
        )
