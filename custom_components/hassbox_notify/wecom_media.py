"""企业微信临时素材上传，在集成侧直接调用企业微信接口。"""

from __future__ import annotations

import aiohttp
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession

MEDIA_UPLOAD_URL = "https://qyapi.weixin.qq.com/cgi-bin/media/upload"


async def async_upload_media(
    hass: HomeAssistant,
    access_token: str,
    media_type: str,
    content: bytes,
    filename: str,
    content_type: str,
) -> str:
    """上传素材并返回 media_id，失败时抛出 ValueError。"""
    form = aiohttp.FormData()
    form.add_field(
        "media", content, filename=filename, content_type=content_type
    )
    session = async_get_clientsession(hass)
    async with session.post(
        MEDIA_UPLOAD_URL,
        params={"access_token": access_token, "type": media_type},
        data=form,
    ) as response:
        result = await response.json(content_type=None)

    if result.get("errcode") not in (0, None):
        raise ValueError(result.get("errmsg") or "企业微信素材上传失败")
    media_id = result.get("media_id")
    if not media_id:
        raise ValueError("企业微信未返回 media_id")
    return str(media_id)
