"""网页后端：静态页面 + JSON 接口。建议只监听本机，由反向代理加 HTTPS 后对外；可选内置密码（APP_PASSWORD）。"""
import asyncio
import base64
import hmac
import json
import logging
import re
import time

from aiohttp import web

from .config import MEDIA, STATIC, load_tag_config, load_tags
from .store import mark_snippets
from .xapi import XError

log = logging.getLogger("xr.web")

MEDIA_NAME = re.compile(r"^[A-Za-z0-9_.-]+\.(jpg|png)$")
POST_ID = r"{id:\d{1,20}}"


def dumps(o):
    return json.dumps(o, ensure_ascii=False)


def jresp(o, status=200):
    return web.json_response(o, status=status, dumps=dumps)


def basic_auth(user, password):
    """设置了 APP_PASSWORD 就要求浏览器登录（HTTP Basic）。没设置就不管，交给反向代理。"""
    want = "Basic " + base64.b64encode(f"{user}:{password}".encode()).decode()

    @web.middleware
    async def guard(req, handler):
        if not hmac.compare_digest(req.headers.get("Authorization", "").encode(), want.encode()):
            return web.Response(status=401, text="需要登录", headers={"WWW-Authenticate": 'Basic realm="x-reader"'})
        return await handler(req)
    return guard


@web.middleware
async def csrf_guard(req, handler):
    # 浏览器会自动带上登录信息，所以改数据的请求要求一个自定义请求头：别的网站发不出来
    if req.method == "POST" and req.headers.get("X-XR") != "1":
        return jresp({"error": "缺少请求头"}, 403)
    return await handler(req)


class Web:
    def __init__(self, store, xapi, syncer, ai, env):
        self.store, self.xapi, self.syncer, self.ai, self.env = store, xapi, syncer, ai, env
        self.tasks = set()

    def _bg(self, coro):
        t = asyncio.get_running_loop().create_task(coro)
        self.tasks.add(t)
        t.add_done_callback(self.tasks.discard)

    def app(self):
        mws = [csrf_guard]
        if self.env.get("APP_PASSWORD"):
            mws.insert(0, basic_auth(self.env.get("APP_USER") or "admin", self.env["APP_PASSWORD"]))
        app = web.Application(middlewares=mws)
        app.add_routes([
            web.get("/", self.index),
            web.get("/api/status", self.status),
            web.get("/api/posts", self.posts),
            web.get(f"/api/posts/{POST_ID}", self.post),
            web.post(f"/api/posts/{POST_ID}", self.update),
            web.post("/api/sync", self.sync),
            web.post("/api/ai/retry", self.ai_retry),
            web.get(f"/go/{POST_ID}", self.go),
            web.get("/auth/start", self.auth_start),
            web.get("/auth/callback", self.auth_callback),
            web.get("/media/{name}", self.media),
        ])
        return app

    async def index(self, req):
        return web.FileResponse(STATIC / "index.html", headers={"Cache-Control": "no-store"})

    async def status(self, req):
        s = self.store
        cfg = load_tag_config()
        q = req.query
        st = q.get("status", "all")
        cat = None                       # 选中的分类：细分标签，或大类下的全部细分
        if q.get("tag"):
            cat = [q["tag"]]
        elif q.get("group"):
            cat = next(([t["name"] for t in g["tags"]] for g in cfg["groups"] if g["name"] == q["group"]), ["\x00"])
        counts = s.counts(st, cat)
        counts["groups"] = s.group_counts(cfg["groups"], st)
        return jresp({
            "x_configured": self.xapi.configured,
            "x_connected": self.xapi.connected and bool(s.get("me_id")),
            "me": s.get("me_username"),
            "ai": self.ai.enabled,
            "model": self.env.get("MODEL_TAG"),
            "syncing": self.syncer.running,
            "last_sync": int(s.get("last_sync") or 0),
            "last_new": int(s.get("last_new") or 0),
            "last_error": s.get("last_error") or "",
            "sync_minutes": int(self.env.get("SYNC_MINUTES", "15")),
            "counts": counts,
            "tags": [t["name"] for g in cfg["groups"] for t in g["tags"]],
            "tag_groups": [{"name": g["name"], "tags": [t["name"] for t in g["tags"]]} for g in cfg["groups"]],
            "cost": s.cost_summary(),
            "fields": json.loads(s.get("fields_used") or "null"),
        })

    async def posts(self, req):
        q = req.query
        try:
            offset = max(0, int(q.get("offset", 0)))
            limit = min(100, max(1, int(q.get("limit", 40))))
        except ValueError:
            return jresp({"error": "参数不对"}, 400)
        group_tags = None
        if q.get("group"):
            group_tags = next(([t["name"] for t in g["tags"]] for g in load_tag_config()["groups"]
                               if g["name"] == q["group"]), ["\x00"])
        rows = self.store.list_posts(q.get("status", "todo"), q.get("tag", ""), q.get("q", ""),
                                     q.get("sort", "seq"), offset, limit, group_tags)
        return jresp(rows)

    async def post(self, req):
        p = self.store.get_post(req.match_info["id"])
        if not p:
            return jresp({"error": "没有这条"}, 404)
        qd = p.get("quoted")
        if qd and qd.get("author_id"):
            r = self.store.db.execute("SELECT username, name, avatar FROM authors WHERE id=?",
                                      (qd["author_id"],)).fetchone()
            if r:
                qd.update(dict(r))
        return jresp(p)

    async def update(self, req):
        pid = req.match_info["id"]
        if not self.store.get_post(pid):
            return jresp({"error": "没有这条"}, 404)
        try:
            body = await req.json()
        except ValueError:
            return jresp({"error": "不是 JSON"}, 400)
        tags = body.get("tags")
        if tags is not None:
            allowed = load_tags()
            tags = [t for t in tags if t in allowed][:5]
        marks = body.get("marks")
        if marks is not None:
            if not isinstance(marks, dict) or len(marks) > 40 or any(
                    not isinstance(k, str) or len(k) > 40 or not (v is None or (isinstance(v, str) and len(v) < 400000))
                    for k, v in marks.items()):
                return jresp({"error": "标注格式不对"}, 400)
        self.store.update_post(pid, status=body.get("status"), note=body.get("note"), tags=tags, marks=marks)
        p = self.store.get_post(pid)
        p["hl"], p["hl_n"] = mark_snippets(p.get("marks"))
        return jresp(p)

    async def sync(self, req):
        if not (self.xapi.connected and self.store.get("me_id")):
            return jresp({"error": "还没有连接 X 账号"}, 400)
        if self.syncer.running:
            return jresp({"ok": True, "msg": "正在同步"})
        wait = 60 - (time.time() - self.syncer.last_manual)
        if wait > 0:
            return jresp({"error": f"刚同步过，{int(wait)} 秒后再试"}, 429)
        self.syncer.last_manual = time.time()
        self._bg(self.syncer.run())
        return jresp({"ok": True, "msg": "开始同步"})

    async def ai_retry(self, req):
        self.store.reset_ai_errors()
        self.syncer.wake.set()
        return jresp({"ok": True})

    async def go(self, req):
        pid = req.match_info["id"]
        p = self.store.get_post(pid)
        if not p:
            raise web.HTTPNotFound()
        self.store.update_post(pid, opened=True)
        raise web.HTTPFound(f"https://x.com/{p.get('username') or 'i'}/status/{pid}")

    async def auth_start(self, req):
        if not self.xapi.configured:
            return web.Response(text="还没有填 X 的 Client ID（在 Mac 上运行 set-x-app.sh）", status=400)
        raise web.HTTPFound(self.xapi.auth_url())

    async def auth_callback(self, req):
        if req.query.get("error"):
            return web.Response(text=f"X 登录没有完成：{req.query.get('error')}", status=400)
        try:
            me = await self.xapi.finish(req.query.get("state", ""), req.query.get("code", ""))
        except XError as e:
            log.warning("X 登录失败：%s", e)
            return web.Response(text=f"X 登录失败：{e}", status=400)
        log.info("已连接 X 账号 @%s", me.get("username"))
        self._bg(self.syncer.run())
        raise web.HTTPFound("/#connected")

    async def media(self, req):
        name = req.match_info["name"]
        if not MEDIA_NAME.match(name) or not (MEDIA / name).is_file():
            raise web.HTTPNotFound()
        return web.FileResponse(MEDIA / name, headers={"Cache-Control": "public, max-age=31536000, immutable"})
