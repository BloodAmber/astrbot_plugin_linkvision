import asyncio
import base64
import io
import ipaddress
import json
from urllib.parse import urljoin
from urllib.request import getproxies

import aiohttp
from PIL import Image, ImageOps
from yarl import URL

from .cards import platform

CDNS = (
    "hdslb.com",
    "biliimg.com",
    "xhscdn.com",
    "xiaohongshu.com",
    "douyinpic.com",
    "douyinstatic.com",
    "byteimg.com",
    "zhimg.com",
    "qpic.cn",
    "mmbiz.qpic.cn",
    "douyincdn.com",
)
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
    "Accept-Language": "zh-CN,zh;q=0.9",
}


class PublicResolver(aiohttp.ThreadedResolver):
    async def resolve(self, *args, **kwargs):
        records = await super().resolve(*args, **kwargs)
        for record in records:
            ip = ipaddress.ip_address(record["host"])
            if not ip.is_global or ip.is_multicast:
                raise OSError("non-public address")
        return records


def jpeg(raw):
    with Image.open(io.BytesIO(raw), formats=["JPEG", "PNG", "WEBP", "GIF"]) as im:
        if im.width * im.height > 20000000:
            raise ValueError("image too large")
        im.thumbnail((1440, 1440))
        out = io.BytesIO()
        ImageOps.exif_transpose(im).convert("RGB").save(out, "JPEG", quality=82)
        return "data:image/jpeg;base64," + base64.b64encode(out.getvalue()).decode()


class Network:
    def __init__(self, config):
        self.config = config
        self.session = None
        self.workers = asyncio.Semaphore(3)
        self.proxy = getproxies().get("https")

    async def close(self):
        if self.session:
            await self.session.close()

    async def fetch(self, url, site, image=False, expand=False):
        if self.session is None:
            self.session = aiohttp.ClientSession(
                connector=aiohttp.TCPConnector(
                    resolver=None if self.proxy else PublicResolver(), limit=12
                ),
                timeout=aiohttp.ClientTimeout(total=4),
                cookie_jar=aiohttp.DummyCookieJar(),
            )
        url = "https:" + url if url.startswith("//") else url
        for step in range(6):
            u = URL(url)
            host = u.host or ""
            if (
                u.scheme not in ("http", "https")
                or u.user is not None
                or not u.is_default_port()
            ):
                raise ValueError("invalid URL")
            if image:
                if not any(host == d or host.endswith("." + d) for d in CDNS):
                    raise ValueError("unknown CDN")
            elif platform(str(u)) != site:
                raise ValueError("unexpected redirect")
            u = u.with_scheme("https").with_fragment(None)
            if (
                expand
                and step
                and host
                in (
                    "www.bilibili.com",
                    "m.bilibili.com",
                    "www.xiaohongshu.com",
                    "t.bilibili.com",
                )
            ):
                return str(u), b""
            headers = HEADERS.copy()
            if host.endswith(("douyin.com", "iesdouyin.com")):
                headers["User-Agent"] = (
                    "Mozilla/5.0 (iPhone; CPU iPhone OS 17_4 like Mac OS X) AppleWebKit/605.1.15 Version/17.4 Mobile/15E148 Safari/604.1"
                )
            if site in ("bili", "xhs"):
                headers["Referer"] = (
                    "https://www.bilibili.com/"
                    if site == "bili"
                    else "https://www.xiaohongshu.com/"
                )
            send_cookie = (
                host == "api.bilibili.com"
                and u.path.startswith(("x/", "/x/"))
                or host == "www.bilibili.com"
                and u.path.startswith(("/video/", "/opus/", "/read/"))
                or host == "www.xiaohongshu.com"
                and u.path.startswith(("/explore/", "/discovery/item/"))
            )
            if not image and send_cookie:
                cookie = self.config.get(site + "_cookie", "").strip()
                if cookie:
                    headers["Cookie"] = cookie
            async with self.session.get(
                u, headers=headers, proxy=self.proxy, allow_redirects=False
            ) as resp:
                if resp.status in (301, 302, 303, 307, 308):
                    url = urljoin(str(u), resp.headers["Location"])
                    continue
                resp.raise_for_status()
                if image and not resp.content_type.startswith("image/"):
                    raise ValueError("not image")
                if not image and resp.content_type not in (
                    "text/html",
                    "text/plain",
                    "application/json",
                    "application/xhtml+xml",
                ):
                    raise ValueError("not a page")
                body = bytearray()
                async for chunk in resp.content.iter_chunked(65536):
                    body.extend(chunk)
                    if len(body) > (6000000 if image else 4000000):
                        raise ValueError("response too large")
                return str(u), bytes(body)
        raise ValueError("redirect limit")

    async def api(self, path, **params):
        url = URL("https://api.bilibili.com/" + path).with_query(params)
        _, body = await self.fetch(str(url), "bili")
        result = json.loads(body)
        if result.get("code") != 0:
            raise ValueError("API unavailable")
        return result["data"]

    async def photo(self, url, site):
        async with self.workers:
            _, raw = await self.fetch(url, site, image=True)
            return await asyncio.to_thread(jpeg, raw)
