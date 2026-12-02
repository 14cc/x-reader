"""定时同步收藏夹 + 后台补外链正文和 AI 标签。

省钱的做法：平时每次只要最新 5 条，碰到已经存过的就停；全是新的才往后翻页。
X 对同一 UTC 日内重复返回的同一条推文只收一次钱，所以一天多次同步几乎不多花钱。
"""
import asyncio
import html
import json
import logging
import os
import re
import time

from . import links as links_mod
from .config import MEDIA, load_tag_config
from .xapi import XError

log = logging.getLogger("xr.sync")

PRICE_POST = 0.001      # 自己的收藏：owned read
PRICE_QUOTED = 0.005    # 引用的推文：官方没写附带返回的收不收费，按收费估
PRICE_USER = 0.010
PAGE = 20               # 翻页时每页条数，见 _pull 的说明
SAFE_NAME = re.compile(r"[^A-Za-z0-9_.-]")
STATUS_RE = re.compile(r"https?://(?:www\.|mobile\.)?(?:x|twitter)\.com/\w+/status/(\d+)")


def expand_text(text, entities, drop_status_ids=()):
    """t.co 短链换成真实地址；图片链接和引用推文的链接去掉（下面会单独显示）。"""
    text = text or ""
    urls = []
    for u in (entities or {}).get("urls") or []:
        short = u.get("url")
        if not short:
            continue
        exp = u.get("expanded_url") or short
        disp = u.get("display_url") or ""
        m = STATUS_RE.match(exp)
        if u.get("media_key") or disp.startswith(("pic.x.com", "pic.twitter.com")) or "/photo/" in exp \
                or "/video/" in exp or (m and m.group(1) in drop_status_ids):
            text = text.replace(short, "")
        else:
            text = text.replace(short, exp)
            urls.append(exp)
    return html.unescape(text).strip(), urls


def media_item(m):
    video = m.get("type") in ("video", "animated_gif")
    best = None
    for v in m.get("variants") or []:
        if v.get("content_type") == "video/mp4" and (not best or (v.get("bit_rate") or 0) > (best.get("bit_rate") or 0)):
            best = v
    return {"key": m.get("media_key"), "type": m.get("type"), "src": m.get("url") or m.get("preview_image_url"),
            "width": m.get("width"), "height": m.get("height"), "alt": m.get("alt_text"),
            "video": video, "video_url": best.get("url") if best else None, "duration_ms": m.get("duration_ms")}


def article_of(obj, media_map):
    """X 长文：标题、纯文本正文、封面、文中图片。（接口只给纯文本，图片在文中的位置拿不到）"""
    a = obj.get("article") or {}
    if not a.get("plain_text") and not a.get("title"):
        return None
    cover = media_map.get(a.get("cover_media"))
    images = [media_item(media_map[k]) for k in a.get("media_entities") or [] if k in media_map]
    return {"title": a.get("title"), "text": a.get("plain_text") or "", "preview": a.get("preview_text"),
            "cover": media_item(cover) if cover else None, "images": images, "fetched": True}


def post_refs(p):
    return p.get("referenced_posts") or p.get("referenced_tweets") or []


def normalize(p, inc):
    media_map = {m.get("media_key"): m for m in inc.get("media") or []}
    posts_map = {q.get("id"): q for q in (inc.get("posts") or inc.get("tweets") or [])}
    note = p.get("note_post") or p.get("note_tweet") or {}
    quoted_ref = next((r for r in post_refs(p) if r.get("type") == "quoted"), None)
    replied_ref = next((r for r in post_refs(p) if r.get("type") == "replied_to"), None)
    qid = quoted_ref.get("id") if quoted_ref else None
    text, urls = expand_text(note.get("text") or p.get("text"), note.get("entities") or p.get("entities"),
                             {qid} if qid else ())

    def media_of(obj):
        return [media_item(media_map[k]) for k in ((obj.get("attachments") or {}).get("media_keys") or [])
                if k in media_map]

    quoted = None
    if qid:
        q = posts_map.get(qid)
        if q:
            qnote = q.get("note_post") or q.get("note_tweet") or {}
            qtext, _ = expand_text(qnote.get("text") or q.get("text"), qnote.get("entities") or q.get("entities"))
            quoted = {"id": qid, "author_id": q.get("author_id"), "text": qtext,
                      "created_at": q.get("created_at"), "media": media_of(q)}
            qa = article_of(q, media_map)
            if qa:
                quoted["article"] = qa
        else:
            quoted = {"id": qid, "author_id": None, "text": "", "missing": True}
    article = p.get("article") or {}
    return {
        "id": p["id"], "author_id": p.get("author_id"), "created_at": (p.get("created_at") or "")[:19],
        "lang": p.get("lang"), "text": text, "metrics": p.get("public_metrics") or {},
        "media": media_of(p), "quoted": quoted, "article": article_of(p, media_map),
        "raw": {"post": p, "urls": urls, "article": article,
                "replied_to": replied_ref.get("id") if replied_ref else None},
    }


class Syncer:
    def __init__(self, store, xapi, ai, env, session):
        self.store, self.xapi, self.ai, self.env, self.session = store, xapi, ai, env, session
        self.lock = asyncio.Lock()
        self.wake = asyncio.Event()
        self.running = False
        self.last_manual = 0

    # ---------- 同步 ----------
    async def run(self, full=False, max_posts=None):
        if self.lock.locked():
            return False
        async with self.lock:
            self.running = True
            try:
                n = await self._pull(full, max_posts)
                await self._authors()
                self.store.set("last_sync", str(int(time.time())))
                self.store.set("last_new", str(n))
                self.store.set("last_error", "")
                self.store.prune_charged()
                if n:
                    log.info("同步完成，新收藏 %d 条", n)
                self.wake.set()
            except XError as e:
                log.warning("同步失败：%s", e)
                self.store.set("last_error", str(e))
            except Exception as e:  # noqa: BLE001
                log.exception("同步出错")
                self.store.set("last_error", f"{type(e).__name__}: {e}")
            finally:
                self.running = False
        return True

    async def _pull(self, full, max_posts=None):
        """平时只看最新 5 条，遇到已有的就停；第一次或 full=True 时一直往前翻（X 最多给最近 800 条）。
        注意：每页要 100 条时 X 会少给几条且不给 next_token，翻不了页；每页 20 条翻页正常（2026-12 实测）。"""
        me = self.store.get("me_id")
        if not me:
            raise XError(401, "还没有连接 X 账号")
        first = self.store.get("first_sync_done") != "1"
        if first and not max_posts:            # 第一次同步可以限制条数，控制费用；更早的以后用 xr.backfill 补
            max_posts = int(self.env.get("FIRST_SYNC_MAX") or 0) or None
        size = PAGE if first or full else 5
        if max_posts:
            size = min(size, max_posts)
        token, collected, pages, seen = None, [], 0, 0
        older, hit_known = [], False      # older：排在已有收藏后面的（更早收藏的），补拉时才会有
        while True:
            body = await self.xapi.bookmarks(me, size, token)
            pages += 1
            data = body.get("data") or []
            inc = body.get("includes") or {}
            self.store.charge("post", [p["id"] for p in data], PRICE_POST)
            self.store.charge("quoted", [q["id"] for q in (inc.get("posts") or inc.get("tweets") or [])],
                              PRICE_QUOTED)
            known = self.store.known_ids([p["id"] for p in data])
            for p in data:
                if p["id"] in known:
                    hit_known = True
                    self.store.update_metrics(p["id"], p.get("public_metrics"))
                else:
                    (older if hit_known else collected).append(normalize(p, inc))
            self.store.commit()
            seen += len(data)
            if known and not (first or full):
                break
            if max_posts and seen >= max_posts:
                break
            token = (body.get("meta") or {}).get("next_token")
            if not token or pages >= 60:
                break
            size = min(PAGE, max_posts - seen) if max_posts else PAGE
        now = int(time.time())
        for p in collected + older:
            await self._download_media(p)
            p["first_seen"] = now
            p["status"] = "todo"
        for p in reversed(collected):          # 最早收藏的先插，seq 才是收藏顺序
            self.store.insert_post(p)
        low = self.store.min_seq()
        for i, p in enumerate(older, 1):       # 更早的收藏：seq 接着往小了排
            self.store.insert_post(p, seq=low - i)
        self.store.commit()
        if first:
            self.store.set("first_sync_done", "1")
        return len(collected) + len(older)

    async def _download(self, url, name):
        path = MEDIA / name
        if path.exists() and path.stat().st_size > 0:
            return name
        MEDIA.mkdir(parents=True, exist_ok=True)
        try:
            async with self.session.get(url, timeout=60) as r:
                if r.status != 200:
                    return None
                data = await r.read()
            tmp = path.with_suffix(path.suffix + ".tmp")
            tmp.write_bytes(data)
            tmp.replace(path)
            return name
        except Exception as e:  # noqa: BLE001
            log.warning("下载失败 %s：%s", url, e)
            return None

    @staticmethod
    def _article_media(a):
        return ([a["cover"]] if a and a.get("cover") else []) + list((a or {}).get("images") or [])

    async def _download_media(self, p):
        q = p.get("quoted") or {}
        items = (list(p["media"]) + list(q.get("media") or []) + self._article_media(p.get("article"))
                 + self._article_media(q.get("article")))
        for m in items:
            src = m.get("src")
            if not src:
                continue
            ext = "png" if src.endswith(".png") else "jpg"
            url = src if ("?" in src or m.get("video")) else src + "?name=large"
            m["file"] = await self._download(url, SAFE_NAME.sub("_", m["key"]) + "." + ext)

    async def _authors(self):
        ids = set()
        for r in self.store.db.execute("SELECT author_id, quoted FROM posts"):
            ids.add(r["author_id"])
            if r["quoted"]:
                ids.add((json.loads(r["quoted"]) or {}).get("author_id"))
        missing = self.store.missing_authors(ids)
        if not missing:
            return
        users = await self.xapi.users(missing)
        self.store.charge("user", [u["id"] for u in users], PRICE_USER)
        for u in users:
            avatar = None
            pic = u.get("profile_image_url")
            if pic:
                avatar = await self._download(pic.replace("_normal.", "_200x200."), f"avatar_{u['id']}.jpg")
            self.store.upsert_author(u, avatar)

    # ---------- 后台：外链正文 + AI ----------
    async def worker(self):
        while True:
            try:
                await asyncio.wait_for(self.wake.wait(), timeout=60)
            except asyncio.TimeoutError:
                pass
            self.wake.clear()
            try:
                await self._links()
                await self._articles()
                await self._ai()
                await self._translate()
            except Exception:  # noqa: BLE001
                log.exception("后台处理出错")

    async def _links(self):
        while True:
            rows = self.store.pending_links(10)
            if not rows:
                return
            for r in rows:
                raw = json.loads(r["raw"] or "{}")
                urls = [u for u in raw.get("urls") or [] if links_mod.wanted(u)][:3]
                got = [await links_mod.fetch(self.session, u) for u in urls]
                self.store.set_links(r["id"], got)

    async def _articles(self):
        """补长文：以前导入的只存了纯文本没有图片，引用里的长文没取。每条只取一次。"""
        need = self.store.posts_needing_articles()
        if not need or not self.xapi.connected or time.time() - getattr(self, "_art_fail", 0) < 3600:
            return
        try:
            body = await self.xapi.posts_by_ids(sorted({fid for _, fid, _ in need}))
        except XError as e:
            self._art_fail = time.time()        # 失败了一小时后再试，别每分钟请求一次
            log.warning("补长文失败：%s", e)
            return
        self.store.charge("article", [d["id"] for d in body["data"]], PRICE_QUOTED)
        media_map = {m.get("media_key"): m for m in body["includes"]["media"]}
        got = {d["id"]: article_of(d, media_map) for d in body["data"]}
        for pid, fid, where in need:
            a = got.get(fid) or {"title": None, "text": "", "cover": None, "images": [], "fetched": True,
                                 "missing": True}
            for m in self._article_media(a):
                if m.get("src"):
                    ext = "png" if m["src"].endswith(".png") else "jpg"
                    url = m["src"] if "?" in m["src"] else m["src"] + "?name=large"
                    m["file"] = await self._download(url, SAFE_NAME.sub("_", m["key"]) + "." + ext)
            self.store.set_article(pid, a, where)
            log.info("长文已补：%s（%s）%s", pid, where, (a.get("title") or "")[:30])
        self.wake.set()

    async def _translate(self):
        if not self.ai.enabled:
            return
        for _ in range(50):
            rows = self.store.pending_trans(5)
            if not rows:
                return
            for post in rows:
                try:
                    self.store.set_trans(post["id"], await self.ai.translate_post(post))
                except Exception as e:  # noqa: BLE001
                    log.warning("翻译 %s 失败：%s", post["id"], e)
                    self.store.set_trans(post["id"], {"error": str(e)[:300]})
                    if "401" in str(e) or "402" in str(e):
                        return

    async def _ai(self):
        if not self.ai.enabled:
            return
        cfg = load_tag_config()
        for _ in range(100):
            rows = self.store.pending_ai(10)
            if not rows:
                return
            for post in rows:
                if post.get("quoted") and post["quoted"].get("author_id"):
                    post["quoted"]["username"] = self.store.author_username(post["quoted"]["author_id"])
                try:
                    title, summary, picked = await self.ai.tag(post, cfg)
                    self.store.set_ai(post["id"], title, summary, picked)
                except Exception as e:  # noqa: BLE001
                    retry = not str(post.get("ai_error") or "").startswith("retry:")
                    log.warning("AI 处理 %s 失败：%s", post["id"], e)
                    self.store.set_ai_error(post["id"], str(e), retry)
                    if "401" in str(e) or "402" in str(e):
                        return      # key 不对或余额不足：别一条条试下去

    async def scheduler(self):
        if os.environ.get("XR_DEV_NOSYNC"):     # 本地看界面用，不去请求 X
            return
        await asyncio.sleep(5)
        while True:
            if self.xapi.connected and self.store.get("me_id"):
                await self.run()
            await asyncio.sleep(max(5, int(self.env.get("SYNC_MINUTES", "15"))) * 60)
