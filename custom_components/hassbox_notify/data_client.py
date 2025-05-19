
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

    notification_forward_error = {}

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

    async def clear(self):
        self.notification_forward_error = {}

    async def forward(self, notification_id, notification):
        title = None
        message = None
        if notification['title']:
            title = notification['title']
        else:
            title = ""

        if notification['message']:
            message = notification['message']
        else:
            message = ""

        forward_data = {
            "title": title,
            "message": message,
            "wechat": True
        }

        time = notification['created_at'].strftime("%Y-%m-%d %H:%M:%S")
        post_data = {
            "data": forward_data,
            "time": time,
            "token": self.token,
        }
        result = await self.__fetch("notify/send", post_data)

        if result['errcode'] == 401:
            await async_save_to_store(self.hass, "hassbox_notify.config", {})
            self.show_notification_errmsg(forward_data, time, result["errmsg"])

        errmsg_arr = []
        if result['errcode'] != 0 and "errmsg" in result:
            errmsg_arr.append(result['errmsg'])

        if "wechatBatch" in result:
            for item in result["wechatBatch"]:
                if "errmsg" in item:
                    errmsg_arr.append(item['errmsg'])

        if len(errmsg_arr) > 0:
            if notification_id not in self.notification_forward_error:
                self.notification_forward_error[notification_id] = {
                    "errmsg": [time + " - " + ";".join(errmsg_arr)],
                    "notification": [notification]
                }
            else:
                self.notification_forward_error[notification_id]["errmsg"].append(time + " - " + ";".join(errmsg_arr))
                self.notification_forward_error[notification_id]["notification"].append(notification)

            error_message_array = []
            for item in self.notification_forward_error.values():
                if len(item['errmsg']) == 1:
                    error_message = item['errmsg'][0]
                else:
                    error_message = "<br />".join(item['errmsg'])

                notification_string_array = []
                for notification in item['notification']:
                    notification_string = ""
                    if notification['title']:
                        notification_string = "通知标题：<br />" + notification['title'] + "<br /><br />"
                    if notification['message']:
                        notification_string += "通知内容：<br />" + notification['message'] + "<br /><br />"
                    if notification['created_at']:
                        notification_string += "通知时间：<br />" + notification['created_at'].strftime("%Y-%m-%d %H:%M:%S")

                    notification_string_array.append(notification_string)

                notification_string = "<details><summary>查看通知</summary><br />" + "<br /><br />".join(notification_string_array) + "</details>"
                error_message = "错误信息：" + error_message + notification_string
                error_message_array.append(error_message)

            persistent_notification.create(
                self.hass, "\n\n---\n\n".join(error_message_array), title="HassBox 微信通知转发失败", notification_id="hassbox_notify_forward_error"
            )

    async def send(self, data):
        time = datetime.datetime.strftime(datetime.datetime.now(), "%Y-%m-%d %H:%M:%S")
        post_data = {
            "data": data,
            "time": time,
            "token": self.token,
        }
        result = await self.__fetch("notify/send", post_data)

        if result['errcode'] == 401:
            await async_save_to_store(self.hass, "hassbox_notify.config", {})
            self.show_notification_errmsg(data, time, result["errmsg"])

        if result['errcode'] != 0 and "errmsg" in result:
            self.show_notification_errmsg(data, time, result["errmsg"])

        if "wechatBatch" in result:
            for item in result["wechatBatch"]:
                if "errmsg" in item:
                    self.show_notification_errmsg(data, time, item["errmsg"])

        if "sms" in result:
            for item in result["sms"]:
                if "errmsg" in item:
                    self.show_notification_errmsg(data, time, item["errmsg"])

        if "voice" in result:
            for item in result["voice"]:
                if "errmsg" in item:
                    self.show_notification_errmsg(data, time, item["errmsg"])

        return result

    def show_notification_errmsg(self, data, time, errmsg):
        notification_id = "hassbox_notify_" + random_uuid_hex()
        notification_string = ""
        if "title" in data:
            notification_string += "通知标题：<br />" + data["title"] + "<br /><br />"
        if "message" in data:
            notification_string += "通知内容：<br />" + data["message"] + "<br /><br />"
        notification_string += "通知时间：" + time
        error_message = "错误信息：" + errmsg + "<br /><details><summary>查看通知</summary><br />" + notification_string + "</details>"

        persistent_notification.create(
            self.hass, error_message, title="HassBox 微信通知发送失败", notification_id=notification_id
        )
