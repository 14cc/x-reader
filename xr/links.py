"""把推文里的外链网页抓下来，提取标题和正文存到本地（和 Readwise Reader 类似）。"""
import asyncio
import logging
from urllib.parse import urlparse

import aiohttp

log = logging.getLogger("xr.links")

SKIP_HOSTS = {"x.com", "twitter.com", "www.x.com", "www.twitter.com", "mobile.twitter.com",
              "pic.x.com", "pic.twitter.com", "t.co"}
UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0 Safari/537.36")
MAX_BYTES = 3 * 1024 * 1024
MAX_TEXT = 60000


def wanted(url):
    try:
        host = urlparse(url).hostname or ""
    except ValueError:
        return False
    return url.startswith(("http://", "https://")) and host.lower() not in SKIP_HOSTS


def _extract(html, url):
    import trafilatura
    text = trafilatura.extract(html, url=url, include_comments=False, include_tables=True,
                               favor_recall=True) or ""
    meta = trafilatura.extract_metadata(html, default_url=url)
    title = (meta.title if meta else None) or ""
    site = (meta.sitename if meta else None) or urlparse(url).hostname or ""
    desc = (meta.description if meta else None) or ""
    return title.strip(), site.strip(), text.strip()[:MAX_TEXT], desc.strip()


async def fetch(session, url):
    out = {"url": url, "title": "", "site": urlparse(url).hostname or "", "text": "", "error": None}
    try:
        async with session.get(url, headers={"User-Agent": UA, "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8"},
                               timeout=aiohttp.ClientTimeout(total=25), allow_redirects=True) as r:
            out["url"] = str(r.url)
            ctype = r.headers.get("Content-Type", "")
            if r.status >= 400:
                out["error"] = f"网页返回 {r.status}"
                return out
            if "html" not in ctype and "xml" not in ctype:
                out["error"] = f"不是网页（{ctype.split(';')[0] or '未知类型'}）"
                return out
            raw = await r.content.read(MAX_BYTES)
            html = raw.decode(r.charset or "utf-8", errors="replace")
        title, site, text, desc = await asyncio.to_thread(_extract, html, out["url"])
        out.update(title=title, site=site or out["site"], text=text or desc)
        if not out["text"]:
            out["error"] = "没提取到正文"
    except asyncio.TimeoutError:
        out["error"] = "打开超时"
    except Exception as e:  # noqa: BLE001 — 外链千奇百怪，任何错误都只记下来
        out["error"] = f"{type(e).__name__}: {str(e)[:120]}"
    return out
