"""测试用：造几条假收藏，走一遍 normalize + 入库，用来看网页效果。用法：XR_DATA=/tmp/xr-test python -m dev.seed"""
import json
import time

from xr.store import Store
from xr.sync import normalize

body = {
  "data": [
    {"id": "1990000000000000003", "author_id": "11", "created_at": "2026-12-02T03:10:00.000Z", "lang": "zh",
     "text": "链上套利的几个小技巧 1. 加速下载 很多时候需要回放策略…… https://t.co/aaa",
     "note_post": {"text": "链上套利的几个小技巧\n\n1. 加速下载：回放策略时要下载大量区块数据，单个 IP 会被限速，用代理连接池就行。\n2. 选机房：撮合引擎在东京就选东京。\n3. 日志要全，复盘靠它。\n\n详细的写在博客里了 https://t.co/bbb",
                   "entities": {"urls": [{"url": "https://t.co/bbb", "expanded_url": "https://example.com/blog/arb-tips", "display_url": "example.com/blog/arb-tips"}]}},
     "public_metrics": {"like_count": 254, "retweet_count": 17, "reply_count": 18, "bookmark_count": 420, "impression_count": 30120},
     "attachments": {"media_keys": ["3_1"]}},
    {"id": "1990000000000000002", "author_id": "12", "created_at": "2026-12-01T22:00:00.000Z", "lang": "en",
     "text": "Write every trade down. Read it back. Learn your worst day. https://t.co/ccc",
     "entities": {"urls": [{"url": "https://t.co/ccc", "expanded_url": "https://x.com/someone/status/1980000000000000001", "display_url": "x.com/someone/statu…"}]},
     "referenced_posts": [{"type": "quoted", "id": "1980000000000000001"}],
     "public_metrics": {"like_count": 1100, "retweet_count": 92, "reply_count": 20}},
    {"id": "1990000000000000001", "author_id": "11", "created_at": "2026-11-20T08:00:00.000Z", "lang": "zh",
     "text": "这个工具不错 &amp; 免费 https://t.co/ddd https://t.co/eee",
     "entities": {"urls": [{"url": "https://t.co/ddd", "expanded_url": "https://example.org/tool", "display_url": "example.org/tool"},
                           {"url": "https://t.co/eee", "expanded_url": "https://x.com/u/status/1990000000000000001/photo/1", "display_url": "pic.x.com/eee", "media_key": "3_2"}]},
     "public_metrics": {"like_count": 12, "retweet_count": 1, "reply_count": 0}},
  ],
  "includes": {
    "media": [{"media_key": "3_1", "type": "photo", "url": "https://pbs.twimg.com/media/example1.jpg", "width": 1200, "height": 675},
              {"media_key": "3_2", "type": "video", "preview_image_url": "https://pbs.twimg.com/media/example2.jpg",
               "variants": [{"content_type": "video/mp4", "bit_rate": 832000, "url": "https://video.twimg.com/x.mp4"}]}],
    "posts": [{"id": "1980000000000000001", "author_id": "13", "created_at": "2026-11-30T10:00:00.000Z",
               "text": "Most traders don't lose because of bad entries. They lose because they never review."}],
  },
}

s = Store()
now = int(time.time())
for i, raw in enumerate(reversed(body["data"])):
    p = normalize(raw, body["includes"])
    p["first_seen"] = now - (len(body["data"]) - i) * 3600
    p["status"] = "todo" if p["created_at"] >= "2026-12-01T16:00:00" else "history"
    s.insert_post(p)
s.commit()
for uid, un, nm in (("11", "chain_dev", "链上开发者"), ("12", "trade_notes", "Trade Notes"), ("13", "someone", "Someone")):
    s.upsert_author({"id": uid, "username": un, "name": nm, "description": "测试作者", "public_metrics": {"followers_count": 12345}}, None)
s.set("me_id", "99"); s.set("me_username", "tester"); s.set("first_sync_done", "1")
first = s.db.execute("SELECT id FROM posts ORDER BY seq DESC LIMIT 1").fetchone()["id"]
s.set_links(first, [{"url": "https://example.com/blog/arb-tips", "title": "链上套利实战笔记", "site": "example.com", "text": "正文第一段。\n\n" * 80, "error": None}])
s.set_ai(first, "链上套利的三个实用技巧", "讲了回放策略时用代理池绕开限速、按撮合引擎选机房、保留完整日志三点。", ["交易", "加密"])
s.charge("post", ["a", "b", "c"], 0.001)
for r in s.db.execute("SELECT id, status, substr(text,1,40) t FROM posts ORDER BY seq DESC"):
    print(dict(r))
print(json.dumps(s.counts(), ensure_ascii=False), s.cost_summary())
