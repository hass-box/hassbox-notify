DOMAIN = "hassbox_notify"
PACKAGE_NAME = "custom_components.hassbox_notify"
VERSION_STORAGE = 1

PANEL_URL_PATH = "hassbox-notify"
PANEL_TITLE = "HassBox 通知"
PANEL_ICON = "mdi:bell-cog"
STATIC_URL_PATH = "/hassbox_notify/frontend"

CONF_AUTO_FORWARD = "auto_forward"
CONF_TOKEN = "token"
CONF_SERVICE_ID = "service_id"
CONF_INSTANCE_ID = "instance_id"
CONF_INSTANCE_NAME = "instance_name"
CONF_NOTIFICATIONS = "notifications"
CONF_GROUPS = "groups"
CONF_CHANNELS = "channels"
CONF_RECORDS = "records"

# 发送记录最多保留条数
MAX_SEND_RECORDS = 200

CHANNEL_TYPE_PERSISTENT = "persistent"
CHANNEL_TYPE_WECOM = "wecom"
CHANNEL_TYPE_WECOM_BOT = "wecom_bot"
CHANNEL_TYPE_WEBHOOK = "webhook"

# 内置通知：自动转发 HA 通知
BUILTIN_NOTIFICATION_AUTO_FORWARD = "auto_forward"
BUILTIN_NOTIFICATION_CODE = "auto-forward-sidebar"
BUILTIN_NOTIFICATION_NAME = "自动转发 Home Assistant 通知"

BUILTIN_CHANNELS = (
    {
        "id": "persistent",
        "type": CHANNEL_TYPE_PERSISTENT,
        "name": "Home Assistant 通知",
        "builtin": True,
        "enabled": True,
    },
    {
        "id": "wecom",
        "type": CHANNEL_TYPE_WECOM,
        "name": "HassBox 通知",
        "builtin": True,
        "enabled": True,
    },
)

STORAGE_KEY = "hassbox_notify.config"
