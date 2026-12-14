import html
import json
import re
from urllib.parse import unquote, urlsplit

DOMAINS = {
    "bili": ("bilibili.com", "b23.tv", "bili2233.cn"),
    "xhs": ("xiaohongshu.com", "xhslink.com", "xhs.cn"),
    "web": ("douyin.com", "iesdouyin.com", "zhihu.com", "mp.weixin.qq.com"),
}
URL = re.compile(r"""https?://[^\s<>"'\\\[\]{}，。！？、；“”【】]+""", re.I)


def platform(url):
    try:
        host = urlsplit(url).hostname or ""
        for name, domains in DOMAINS.items():
            if any(host == d or host.endswith("." + d) for d in domains):
                return name
    except ValueError:
        pass
    return ""


def kind(part):
    t = part.get("type") if isinstance(part, dict) else getattr(part, "type", "")
    return str(getattr(t, "value", t)).lower()


def field(part, key, default=""):
    if isinstance(part, dict):
        data = part.get("data", part)
        return data.get(key, default) if isinstance(data, dict) else default
    return getattr(part, key, default)


def extract(parts):
    """Return one (platform, URL, title, excerpt, preview) without following nested replies."""
    for part in parts or []:
        t = kind(part)
        if t not in ("json", "xml", "plain", "text"):
            continue
        data = field(part, "text" if t in ("text", "plain") else "data")
        if t == "json" and isinstance(data, str):
            try:
                data = json.loads(data)
            except ValueError:
                pass
        values = {}

        def collect(obj, key="", depth=0):
            if depth > 8:
                return
            if isinstance(obj, dict):
                for k, v in obj.items():
                    collect(v, str(k).lower(), depth + 1)
            elif isinstance(obj, list):
                for v in obj[:12]:
                    collect(v, key, depth + 1)
            elif isinstance(obj, str):
                values.setdefault(key, []).append(
                    html.unescape(obj[:16384].replace("\\/", "/"))
                )

        collect(data)

        def first(keys):
            return next((s for key in keys for s in values.get(key, []) if s), "")[:300]

        title = first(("title", "prompt", "appname"))
        desc = first(("desc", "description", "summary"))
        preview = first(("preview", "cover"))
        if t == "xml" and isinstance(data, str):
            for name, value in re.findall(
                r"<(title|summary)>\s*([^<]{1,300})</\1>", data
            ):
                if name == "title":
                    title = html.unescape(value)
                else:
                    desc = html.unescape(value)
        if preview.startswith(("gchat.qpic.cn/", "qqpublic.qpic.cn/")):
            preview = "https://" + preview
        for key in dict.fromkeys(
            ["qqdocurl", "jumpurl", "url", "contentjumpurl", *values]
        ):
            if key in ("preview", "icon", "cover", "image", "avatar"):
                continue
            for raw in values.get(key, []):
                if "http%" in raw.lower():
                    raw = unquote(raw)
                for match in URL.finditer(raw):
                    url = match.group().rstrip(".,;!?)）】")
                    site = platform(url)
                    if site and len(url) <= 4096:
                        return site, url, title, desc, preview
    return None
