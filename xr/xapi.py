"""X API：OAuth 2.0（PKCE）登录 + 读收藏夹 + 查作者资料。

X 在 2026 年把字段改了名（tweet.fields→post.fields、note_tweet→note_post、includes.tweets→includes.posts）。
这里先用新名字，接口报 400 说参数不认识时自动换旧名字，或者去掉它不认识的字段值。失败的请求不收费。
"""
import base64
import hashlib
import json
import logging
import os
import re
import secrets
import time
from urllib.parse import urlencode

import aiohttp

from .config import TOKEN_FILE

log = logging.getLogger("xr.xapi")

AUTH_URL = "https://x.com/i/oauth2/authorize"
TOKEN_URL = "https://api.x.com/2/oauth2/token"
API = "https://api.x.com/2"
SCOPES = "tweet.read users.read bookmark.read offline.access"

MEDIA_FIELDS = "url,preview_image_url,type,width,height,alt_text,variants,duration_ms"
POST_FIELDS = "created_at,author_id,lang,public_metrics,entities,attachments,conversation_id,article"

# 两套参数名：新（文档现在写的）和旧（以前一直用的）
FIELD_SETS = [
    {"post.fields": POST_FIELDS + ",referenced_posts,note_post",
     "expansions": "attachments.media_keys,referenced_posts,article.cover_media,article.media_entities",
     "media.fields": MEDIA_FIELDS},
    {"tweet.fields": POST_FIELDS + ",referenced_tweets,note_tweet",
     "expansions": "attachments.media_keys,referenced_tweets.id,article.cover_media,article.media_entities",
     "media.fields": MEDIA_FIELDS},
]
USER_FIELDS = "username,name,description,profile_image_url,public_metrics,verified"


class XError(Exception):
    def __init__(self, status, msg, body=None):
        super().__init__(f"X API {status}：{msg}")
        self.status, self.body = status, body or {}


class XAPI:
    def __init__(self, env, session, store):
        self.env, self.session, self.store = env, session, store
        self.pending = {}          # state -> (verifier, ts)
        self.token = self._load()
        self.field_idx = int(store.get("field_set", "0"))
        self.fields = dict(FIELD_SETS[self.field_idx])

    # ---------- 登录 ----------
    @property
    def configured(self):
        return bool(self.env.get("X_CLIENT_ID"))

    @property
    def connected(self):
        return bool(self.token and self.token.get("refresh_token"))

    def redirect_uri(self):
        return self.env["PUBLIC_URL"].rstrip("/") + "/auth/callback"

    def auth_url(self):
        verifier = secrets.token_urlsafe(64)[:96]
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
        state = secrets.token_urlsafe(24)
        now = time.time()
        self.pending = {k: v for k, v in self.pending.items() if now - v[1] < 900}
        self.pending[state] = (verifier, now)
        return AUTH_URL + "?" + urlencode({
            "response_type": "code", "client_id": self.env["X_CLIENT_ID"],
            "redirect_uri": self.redirect_uri(), "scope": SCOPES, "state": state,
            "code_challenge": challenge, "code_challenge_method": "S256"})

    async def finish(self, state, code):
        item = self.pending.pop(state, None)
        if not item:
            raise XError(400, "登录链接已过期或不是从本站发起的，请重新点「连接 X」")
        await self._token_request({"grant_type": "authorization_code", "code": code,
                                   "redirect_uri": self.redirect_uri(), "code_verifier": item[0]})
        me = await self.get("/users/me", {"user.fields": "username,name"})
        self.store.add_cost("user", 1, 0.010)
        d = me.get("data") or {}
        self.store.set("me_id", d.get("id", ""))
        self.store.set("me_username", d.get("username", ""))
        return d

    def _load(self):
        try:
            return json.loads(TOKEN_FILE.read_text())
        except (OSError, ValueError):
            return None

    def _save(self, tok):
        TOKEN_FILE.parent.mkdir(parents=True, exist_ok=True)
        tmp = TOKEN_FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps(tok))
        os.chmod(tmp, 0o600)
        tmp.replace(TOKEN_FILE)
        self.token = tok

    async def _token_request(self, data):
        headers = {"Content-Type": "application/x-www-form-urlencoded"}
        cid, secret = self.env["X_CLIENT_ID"], self.env.get("X_CLIENT_SECRET")
        if secret:
            headers["Authorization"] = "Basic " + base64.b64encode(f"{cid}:{secret}".encode()).decode()
        else:
            data = dict(data, client_id=cid)
        async with self.session.post(TOKEN_URL, data=data, headers=headers,
                                     timeout=aiohttp.ClientTimeout(total=30)) as r:
            body = await r.json(content_type=None)
        if r.status != 200 or "access_token" not in body:
            raise XError(r.status, body.get("error_description") or body.get("error") or str(body)[:200], body)
        tok = {"access_token": body["access_token"],
               # 有的实现刷新后会换新的 refresh_token，有的不换；没给就沿用旧的
               "refresh_token": body.get("refresh_token") or (self.token or {}).get("refresh_token"),
               "expires_at": int(time.time()) + int(body.get("expires_in", 7200)),
               "scope": body.get("scope")}
        self._save(tok)
        return tok

    async def access_token(self, force=False):
        if not self.connected:
            raise XError(401, "还没有连接 X 账号")
        if force or self.token.get("expires_at", 0) - time.time() < 120:
            try:
                await self._token_request({"grant_type": "refresh_token",
                                           "refresh_token": self.token["refresh_token"]})
            except XError as e:
                if e.status in (400, 401):
                    # refresh_token 失效：要重新登录
                    self.token = None
                    TOKEN_FILE.unlink(missing_ok=True)
                raise
        return self.token["access_token"]

    # ---------- 请求 ----------
    async def get(self, path, params, retry=True):
        tok = await self.access_token()
        async with self.session.get(API + path, params=params, headers={"Authorization": f"Bearer {tok}"},
                                    timeout=aiohttp.ClientTimeout(total=60)) as r:
            body = await r.json(content_type=None)
            if r.status == 401 and retry:
                await self.access_token(force=True)
                return await self.get(path, params, retry=False)
            if r.status == 429:
                reset = r.headers.get("x-rate-limit-reset")
                raise XError(429, f"请求太频繁，{reset} 之后再试", body)
            if r.status >= 400:
                raise XError(r.status, body.get("detail") or body.get("title") or str(body)[:300], body)
        return body

    async def get_posts(self, path, params):
        """带 post 字段的请求：参数名不对时自动调整，调好的组合记下来下次直接用。"""
        for _ in range(8):
            try:
                return await self.get(path, dict(params, **self.fields))
            except XError as e:
                if e.status != 400 or not self._adjust(e.body):
                    raise
        raise XError(400, "调整了几次参数，X 还是报错，请看日志")

    def _adjust(self, body):
        text = json.dumps(body, ensure_ascii=False)
        changed = False
        for er in body.get("errors") or []:
            bad_by_param = {}
            # 例：The `tweet.fields` query parameter value [foo] is not one of [...]
            for m in re.finditer(r"`?([\w.]+)`? query parameter value \[([^\]]+)\]", er.get("message") or ""):
                bad_by_param.setdefault(m.group(1), set()).update(x.strip() for x in m.group(2).split(","))
            for pname, bad in (er.get("parameters") or {}).items():
                if isinstance(bad, list):
                    bad_by_param.setdefault(pname, set()).update(str(b) for b in bad)
            for pname, bad in bad_by_param.items():
                if pname in self.fields:
                    vals = self.fields[pname].split(",")
                    keep = [v for v in vals if v not in bad]
                    if keep and keep != vals:
                        log.warning("X 不认识 %s 里的 %s，去掉后重试", pname, set(vals) - set(keep))
                        self.fields[pname] = ",".join(keep)
                        changed = True
        if not changed and self.field_idx + 1 < len(FIELD_SETS) and any(k in text for k in self.fields):
            self.field_idx += 1
            self.fields = dict(FIELD_SETS[self.field_idx])
            self.store.set("field_set", str(self.field_idx))
            log.warning("X 不认识新参数名，改用旧参数名重试")
            changed = True
        if changed:
            self.store.set("fields_used", json.dumps(self.fields))
        return changed

    async def bookmarks(self, user_id, max_results, token=None):
        params = {"max_results": str(max_results)}
        if token:
            params["pagination_token"] = token
        return await self.get_posts(f"/users/{user_id}/bookmarks", params)

    async def posts_by_ids(self, ids):
        """按 id 取推文（补长文的正文和图片用）。"""
        out = {"data": [], "includes": {"media": []}}
        for i in range(0, len(ids), 100):
            body = await self.get_posts("/tweets", {"ids": ",".join(ids[i:i + 100])})
            out["data"] += body.get("data") or []
            out["includes"]["media"] += (body.get("includes") or {}).get("media") or []
        return out

    async def users(self, ids):
        out = []
        for i in range(0, len(ids), 100):
            body = await self.get("/users", {"ids": ",".join(ids[i:i + 100]), "user.fields": USER_FIELDS})
            out += body.get("data") or []
        return out
