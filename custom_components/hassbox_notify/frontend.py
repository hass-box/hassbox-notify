"""HassBox 通知前端资源与侧边栏面板注册。"""

from __future__ import annotations

import logging
import os
from pathlib import Path

from homeassistant.components.frontend import async_remove_panel
from homeassistant.core import HomeAssistant

from .const import PANEL_ICON, PANEL_TITLE, PANEL_URL_PATH, STATIC_URL_PATH

_LOGGER = logging.getLogger(__name__)

WEBCOMPONENT_NAME = "hb-notify-panel"


def _frontend_dir() -> tuple[str, bool]:
    """返回前端产物目录与是否为开发模式。"""
    if dev_path := os.getenv("HB_NOTIFY_FRONTEND_DIR"):
        return str(Path(dev_path) / "hassbox_notify_frontend"), True
    from .hassbox_notify_frontend import locate_dir

    return locate_dir(), False


async def async_register_frontend(hass: HomeAssistant, version: str) -> None:
    """注册静态资源和侧边栏面板。"""
    static_path, dev_mode = _frontend_dir()
    if dev_mode:
        _LOGGER.warning(
            "<HassBox Notify Frontend> Frontend development mode enabled. Do not run in production!"
        )
    await _async_register_static_path(hass, static_path)
    await async_register_panel(hass, version)


async def _async_register_static_path(hass: HomeAssistant, static_path: str) -> None:
    """注册前端静态资源目录，兼容新旧版本 HA。"""
    try:
        from homeassistant.components.http import StaticPathConfig

        await hass.http.async_register_static_paths(
            [StaticPathConfig(STATIC_URL_PATH, static_path, False)]
        )
    except ImportError:
        hass.http.register_static_path(
            STATIC_URL_PATH, static_path, cache_headers=False
        )


async def async_register_panel(hass: HomeAssistant, version: str) -> None:
    """注册侧边栏面板（幂等）。"""
    from homeassistant.components import panel_custom

    if PANEL_URL_PATH in hass.data.get("frontend_panels", {}):
        async_remove_panel(hass, PANEL_URL_PATH)

    await panel_custom.async_register_panel(
        hass,
        frontend_url_path=PANEL_URL_PATH,
        webcomponent_name=WEBCOMPONENT_NAME,
        module_url=f"{STATIC_URL_PATH}/frontend_latest/entrypoint.js?v={version}",
        sidebar_title=PANEL_TITLE,
        sidebar_icon=PANEL_ICON,
        require_admin=True,
    )
