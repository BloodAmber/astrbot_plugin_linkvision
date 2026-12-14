"""Parse only the requested item, excluding recommendations and unrelated scripts."""

import json
import re
from urllib.parse import urlsplit

from bs4 import BeautifulSoup


def state(text, name):
    match = re.search(r"window\." + name + r"\s*=\s*", text)
    if not match:
        return {}
    source = text[match.end() :]
    try:
        return json.JSONDecoder().raw_decode(source)[0]
    except ValueError:
        source = re.sub(
            r'("(?:[^"\\]|\\.)*")|\bundefined\b', lambda m: m.group(1) or "null", source
        )
        try:
            return json.JSONDecoder().raw_decode(source)[0]
        except ValueError:
            return {}


def popular(rows, count):
    result = []
    for row in rows or []:
        if not isinstance(row, dict):
            continue
        user = row.get("userInfo") or row.get("user_info") or row.get("member") or {}
        content = row.get("content", "")
        if isinstance(content, dict):
            content = content.get("message", "")
        if not isinstance(content, str) or not content.strip():
            continue
        likes = str(row.get("likeCount", row.get("like_count", row.get("like", 0))))
        try:
            score = int(
                float(likes.replace("万", "").rstrip("+"))
                * (10000 if "万" in likes else 1)
            )
        except (ValueError, OverflowError):
            score = 0
        item = {
            "昵称": str(user.get("nickname") or user.get("uname") or "匿名")[:60],
            "赞": score,
            "评论": content[:300],
        }
        if item not in result:
            result.append(item)
    return sorted(result, key=lambda item: -item["赞"])[:count]


def page_data(url, raw, site, count):
    text = raw.decode("utf-8", "replace")
    host = urlsplit(url).hostname or ""
    path = urlsplit(url).path
    if re.match(r"/(?:login|404|captcha|passport|signin|verify)(?:/|$)", path):
        return {}
    if site == "xhs":
        if not re.search(r"/(?:explore|discovery/item|note)/[\w-]+", path):
            return {}
        initial = state(text, "__INITIAL_STATE__")
        store = initial.get("note", {})
        match = re.search(r"/(?:explore|discovery/item|note)/([\w-]+)", url)
        key = match.group(1) if match else store.get("firstNoteId")
        detail = store.get("noteDetailMap", {}).get(key) or {}
        mobile = (initial.get("noteData") or {}).get("data") or {}
        note = detail.get("note") or mobile.get("noteData") or {}
        if note and note.get("noteId", key) == key:
            video = note.get("type") == "video"
            images = [
                i.get("urlDefault") or i.get("url") or i.get("urlPre")
                for i in note.get("imageList") or note.get("imagesList") or []
            ]
            comments = detail.get("comments") or mobile.get("commentData") or {}
            rows = comments.get("list") if isinstance(comments, dict) else comments
            return dict(
                title=note.get("title"),
                author=(note.get("user") or {}).get("nickname"),
                body=note.get("desc"),
                video=video,
                images=images,
                comments=popular(rows, count),
            )
    if host.endswith(("douyin.com", "iesdouyin.com")):
        router = state(text, "_ROUTER_DATA")
        for loader in (router.get("loaderData") or {}).values():
            resource = loader.get("videoInfoRes") or loader.get("noteInfoRes") or {}
            items = resource.get("item_list") or []
            if not items:
                continue
            item = items[0]
            photos = item.get("images") or []
            covers = ((item.get("video") or {}).get("cover") or {}).get(
                "url_list"
            ) or []
            return dict(
                title=item.get("title"),
                author=(item.get("author") or {}).get("nickname"),
                body=item.get("desc"),
                video=not photos,
                images=[p["url_list"][0] for p in photos if p.get("url_list")]
                if photos
                else covers[:1],
                comments=popular(resource.get("comments"), count),
            )
    soup = BeautifulSoup(text, "html.parser")

    def meta(name):
        tag = soup.find("meta", attrs={"property": name}) or soup.find(
            "meta", attrs={"name": name}
        )
        return tag.get("content", "").strip() if tag else ""

    def content(selector):
        tag = soup.select_one(selector)
        return tag.get_text("\n", strip=True) if tag else ""

    title = meta("og:title") or content("h1") or content("title")
    if re.search(
        "安全验证|登录后查看|页面不见了|访问受限|验证码|出错啦|请求错误|页面不存在|暂时无法浏览",
        title,
    ):
        return {}
    video = (
        site == "bili"
        and "/video/" in url
        or "douyin.com" in host
        or "video" in meta("og:type")
        or bool(meta("og:video"))
        or bool(soup.video)
    )
    article = soup.select_one(
        "#js_content, .RichText.ztext, .article-holder, article, #detail-desc"
    )
    body = article.get_text("\n", strip=True) if article and not video else ""
    pics = (
        [
            i.get("data-src") or i.get("data-original") or i.get("src")
            for i in article.select("img")[:20]
        ]
        if article and not video
        else []
    )
    if not pics:
        pics = [
            i.get("content")
            for i in soup.select('meta[property="og:image"], meta[name="og:image"]')
        ]
    return dict(
        title=title,
        author=meta("author") or content("#js_name, .author-name"),
        body=body or meta("og:description") or meta("description"),
        images=pics,
        video=bool(video),
        comments=[],
    )


async def bili_data(net, url):
    path = urlsplit(url).path
    video = re.search(r"/(?:video/)?(BV[\da-zA-Z]{10}|av\d+)", path, re.I)
    if video:
        code = video.group(1)
        params = (
            {"aid": code[2:]}
            if code.lower().startswith("av")
            else {"bvid": "BV" + code[2:]}
        )
        info = await net.api("x/web-interface/view", **params)
        return dict(
            title=info["title"],
            author=info["owner"]["name"],
            body=info.get("desc"),
            images=[info.get("pic")],
            video=True,
            thread=(1, info["aid"]),
        )
    dynamic = re.fullmatch(r"/(?:opus/|dynamic/)?(\d+)/?", path)
    if dynamic:
        item = (await net.api("x/polymer/web-dynamic/v1/detail", id=dynamic.group(1)))[
            "item"
        ]
        modules = item["modules"]
        d = modules["module_dynamic"]
        major = d.get("major") or {}
        opus = major.get("opus") or {}
        archive = major.get("archive") or {}
        pics = [
            i.get("url") or i.get("src")
            for i in opus.get("pics") or (major.get("draw") or {}).get("items") or []
        ]
        basic = item.get("basic") or {}
        return dict(
            title=opus.get("title") or archive.get("title"),
            author=modules["module_author"]["name"],
            body=(d.get("desc") or {}).get("text")
            or (opus.get("summary") or {}).get("text")
            or archive.get("desc"),
            video=bool(archive),
            images=[archive.get("cover")] if archive else pics,
            thread=(basic.get("comment_type"), basic.get("comment_id_str")),
        )
    return {}


async def replies(net, thread, count):
    data = await net.api("x/v2/reply", type=thread[0], oid=thread[1], sort=2, pn=1)
    return popular((data.get("hots") or []) + (data.get("replies") or []), count)
