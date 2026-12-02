"""SQLite 存储：收藏的推文、作者、费用估算、少量状态。"""
import html
import json
import re
import sqlite3
from html.parser import HTMLParser
import time
from datetime import datetime, timezone

from .config import DB_FILE

MARK_TAGS = {"b", "strong", "u", "span", "font"}


class _Marked(HTMLParser):
    """从标注 HTML 里挑出最外层被加粗/下划线/上色的片段，给列表卡片显示。"""
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.out, self.cur, self.depth = [], None, 0

    def handle_starttag(self, tag, attrs):
        if tag == "br":
            if self.cur is not None:
                self.cur.append(" ")
            return
        if self.cur is None and tag in MARK_TAGS:
            self.cur, self.depth = [], 0
        if self.cur is not None:
            self.cur.append(self.get_starttag_text())
            self.depth += 1

    def handle_endtag(self, tag):
        if self.cur is None or tag == "br":
            return
        self.cur.append(f"</{tag}>")
        self.depth -= 1
        if self.depth <= 0:
            seg = "".join(self.cur)
            if re.sub(r"<[^>]+>", "", seg).strip():
                self.out.append(seg)
            self.cur = None

    def handle_data(self, data):
        if self.cur is not None:
            self.cur.append(html.escape(data, quote=False))


def mark_snippets(marks, limit=4):
    """{区块: html} → (前几段标注片段, 一共多少段)。原文和译文都标了就各算各的。"""
    segs = []
    for v in (marks or {}).values():
        if isinstance(v, str) and "<" in v:
            p = _Marked()
            try:
                p.feed(v)
                p.close()
            except Exception:
                continue
            segs += p.out
    return segs[:limit], len(segs)

STATUSES = ("todo", "done", "archive")

SCHEMA = """
CREATE TABLE IF NOT EXISTS posts (
    seq        INTEGER PRIMARY KEY AUTOINCREMENT,   -- 越大 = 越晚收藏
    id         TEXT UNIQUE NOT NULL,
    author_id  TEXT,
    created_at TEXT,
    lang       TEXT,
    text       TEXT,                 -- 全文（t.co 已换成真实链接，图片链接已去掉）
    metrics    TEXT,
    media      TEXT,                 -- [{key,type,file,thumb,width,height,alt,video}]
    quoted     TEXT,                 -- 引用的推文 {id,author_id,username,name,text,created_at,media}
    links      TEXT,                 -- [{url,title,site,text,error}]
    links_done INTEGER DEFAULT 0,
    raw        TEXT,
    first_seen INTEGER,
    status     TEXT DEFAULT 'todo',
    opened_at  INTEGER,
    done_at    INTEGER,
    note       TEXT DEFAULT '',
    ai_title   TEXT,
    ai_summary TEXT,
    tags       TEXT DEFAULT '[]',
    ai_at      INTEGER,
    ai_error   TEXT,
    article    TEXT,                 -- X 长文 {title,text,preview,cover,images,fetched}
    trans      TEXT,                 -- 中文翻译 {text,quoted,article_title,article,error}
    trans_at   INTEGER,
    marks      TEXT                  -- 我在原文上的标注 {区块: 带格式的 HTML}
);
CREATE INDEX IF NOT EXISTS posts_status ON posts(status, seq);
CREATE TABLE IF NOT EXISTS authors (
    id          TEXT PRIMARY KEY,
    username    TEXT,
    name        TEXT,
    description TEXT,
    avatar      TEXT,
    followers   INTEGER,
    verified    INTEGER,
    raw         TEXT,
    fetched_at  INTEGER
);
CREATE TABLE IF NOT EXISTS kv (k TEXT PRIMARY KEY, v TEXT);
CREATE TABLE IF NOT EXISTS costs (day TEXT, kind TEXT, n INTEGER, usd REAL, PRIMARY KEY (day, kind));
CREATE TABLE IF NOT EXISTS charged (day TEXT, rid TEXT, PRIMARY KEY (day, rid));
"""


def utc_day(ts=None):
    return datetime.fromtimestamp(ts or time.time(), timezone.utc).strftime("%Y-%m-%d")


def _j(v, default):
    try:
        return json.loads(v) if v else default
    except (TypeError, ValueError):
        return default


class Store:
    def __init__(self, path=DB_FILE):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(str(path), check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.executescript(SCHEMA)
        have = {r[1] for r in self.db.execute("PRAGMA table_info(posts)")}
        for col, typ in (("article", "TEXT"), ("trans", "TEXT"), ("trans_at", "INTEGER"), ("marks", "TEXT")):
            if col not in have:
                self.db.execute(f"ALTER TABLE posts ADD COLUMN {col} {typ}")
        # 以前只存在 raw 里的长文正文，搬到 article 列（图片之后补）
        for r in self.db.execute("SELECT id, raw FROM posts WHERE article IS NULL AND raw LIKE '%\"plain_text\"%'").fetchall():
            a = (_j(r["raw"], {}) or {}).get("article") or {}
            if a.get("plain_text"):
                self.db.execute("UPDATE posts SET article=? WHERE id=?", (json.dumps(
                    {"title": a.get("title"), "text": a.get("plain_text"), "preview": a.get("preview_text"),
                     "cover": None, "images": []}, ensure_ascii=False), r["id"]))
        # 2026-12-02 起只有三种状态：「历史」并入待归纳，「不要了」改名「归档」
        self.db.execute("UPDATE posts SET status='todo' WHERE status='history'")
        self.db.execute("UPDATE posts SET status='archive' WHERE status='skip'")
        self.db.commit()

    # ---------- kv ----------
    def get(self, k, default=None):
        r = self.db.execute("SELECT v FROM kv WHERE k=?", (k,)).fetchone()
        return r["v"] if r else default

    def set(self, k, v):
        self.db.execute("INSERT INTO kv(k,v) VALUES(?,?) ON CONFLICT(k) DO UPDATE SET v=excluded.v", (k, v))
        self.db.commit()

    # ---------- posts ----------
    def known_ids(self, ids):
        if not ids:
            return set()
        q = "SELECT id FROM posts WHERE id IN (%s)" % ",".join("?" * len(ids))
        return {r["id"] for r in self.db.execute(q, list(ids))}

    def min_seq(self):
        r = self.db.execute("SELECT MIN(seq) FROM posts").fetchone()
        return r[0] if r and r[0] is not None else 1

    def insert_post(self, p, seq=None):
        """p 是 sync 整理好的 dict。按「最早收藏的先插」的顺序调用，seq 才会对。
        补拉的旧收藏传 seq（比现有的都小），这样它们排在现有收藏后面。"""
        self.db.execute(
            """INSERT OR IGNORE INTO posts(seq,id,author_id,created_at,lang,text,metrics,media,quoted,raw,first_seen,status,article)
               VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (seq, p["id"], p["author_id"], p["created_at"], p.get("lang"), p["text"],
             json.dumps(p.get("metrics") or {}), json.dumps(p.get("media") or [], ensure_ascii=False),
             json.dumps(p.get("quoted"), ensure_ascii=False) if p.get("quoted") else None,
             json.dumps(p.get("raw") or {}, ensure_ascii=False), p["first_seen"], p["status"],
             json.dumps(p["article"], ensure_ascii=False) if p.get("article") else None))

    def update_metrics(self, pid, metrics):
        self.db.execute("UPDATE posts SET metrics=? WHERE id=?", (json.dumps(metrics or {}), pid))

    def commit(self):
        self.db.commit()

    def pending_links(self, limit=20):
        return [dict(r) for r in self.db.execute(
            "SELECT id, raw, text FROM posts WHERE links_done=0 ORDER BY seq DESC LIMIT ?", (limit,))]

    def set_links(self, pid, links):
        self.db.execute("UPDATE posts SET links=?, links_done=1 WHERE id=?",
                        (json.dumps(links, ensure_ascii=False), pid))
        self.db.commit()

    def pending_ai(self, limit=20):
        rows = self.db.execute(
            """SELECT p.*, a.username, a.name, a.description AS author_desc FROM posts p
               LEFT JOIN authors a ON a.id=p.author_id
               WHERE p.ai_at IS NULL AND p.links_done=1 AND (p.ai_error IS NULL OR p.ai_error LIKE 'retry:%')
               ORDER BY p.seq DESC LIMIT ?""", (limit,))
        return [self._row(r) for r in rows]

    def set_ai(self, pid, title, summary, tags):
        self.db.execute("UPDATE posts SET ai_title=?, ai_summary=?, tags=?, ai_at=?, ai_error=NULL WHERE id=?",
                        (title, summary, json.dumps(tags, ensure_ascii=False), int(time.time()), pid))
        self.db.commit()

    def set_ai_error(self, pid, err, retry):
        self.db.execute("UPDATE posts SET ai_error=? WHERE id=?", (("retry:" if retry else "") + err[:300], pid))
        self.db.commit()

    def reset_ai_all(self):
        """全部重新让 AI 起标题、摘要、打标签（换了标签清单之后用）。"""
        n = self.db.execute("UPDATE posts SET ai_at=NULL, ai_error=NULL").rowcount
        self.db.commit()
        return n

    # ---------- 长文 ----------
    def posts_needing_articles(self):
        """正文或引用里是 X 长文、但长文的图片/正文还没取过的。"""
        out = []
        for r in self.db.execute("SELECT id, text, quoted, article FROM posts").fetchall():
            a, q = _j(r["article"], None), _j(r["quoted"], None)
            if ("/i/article/" in (r["text"] or "") or a) and not (a or {}).get("fetched"):
                out.append((r["id"], r["id"], "post"))
            if q and q.get("id") and "/i/article/" in (q.get("text") or "") and not (q.get("article") or {}).get("fetched"):
                out.append((r["id"], q["id"], "quoted"))
        return out

    def set_article(self, pid, article, where):
        if where == "post":
            self.db.execute("UPDATE posts SET article=?, ai_at=NULL, ai_error=NULL, trans_at=NULL WHERE id=?",
                            (json.dumps(article, ensure_ascii=False), pid))
        else:
            q = _j(self.db.execute("SELECT quoted FROM posts WHERE id=?", (pid,)).fetchone()["quoted"], {}) or {}
            q["article"] = article
            self.db.execute("UPDATE posts SET quoted=?, ai_at=NULL, ai_error=NULL, trans_at=NULL WHERE id=?",
                            (json.dumps(q, ensure_ascii=False), pid))
        self.db.commit()

    # ---------- 翻译 ----------
    def pending_trans(self, limit=5):
        retry_before = int(time.time()) - 3600
        rows = self.db.execute(
            """SELECT p.* FROM posts p WHERE p.ai_at IS NOT NULL AND
               (p.trans_at IS NULL OR (p.trans LIKE '{"error"%' AND p.trans_at < ?))
               ORDER BY p.seq DESC LIMIT ?""", (retry_before, limit))
        return [self._row(r) for r in rows]

    def set_trans(self, pid, trans):
        self.db.execute("UPDATE posts SET trans=?, trans_at=? WHERE id=?",
                        (json.dumps(trans, ensure_ascii=False), int(time.time()), pid))
        self.db.commit()

    def reset_ai_errors(self):
        self.db.execute("UPDATE posts SET ai_error=NULL WHERE ai_at IS NULL AND ai_error IS NOT NULL")
        self.db.commit()

    def update_post(self, pid, status=None, note=None, opened=False, tags=None, marks=None):
        now = int(time.time())
        if marks:                         # 按区块合并；值为 null 表示清掉这个区块的标注
            r = self.db.execute("SELECT marks FROM posts WHERE id=?", (pid,)).fetchone()
            cur = _j(r["marks"], {}) if r else {}
            for k, v in marks.items():
                if v is None:
                    cur.pop(k, None)
                else:
                    cur[k] = v
            self.db.execute("UPDATE posts SET marks=? WHERE id=?", (json.dumps(cur, ensure_ascii=False), pid))
        if status in STATUSES:
            self.db.execute("UPDATE posts SET status=?, done_at=? WHERE id=?",
                            (status, now if status == "done" else None, pid))
        if note is not None:
            self.db.execute("UPDATE posts SET note=? WHERE id=?", (note[:20000], pid))
        if tags is not None:
            self.db.execute("UPDATE posts SET tags=? WHERE id=?", (json.dumps(tags, ensure_ascii=False), pid))
        if opened:
            self.db.execute("UPDATE posts SET opened_at=? WHERE id=?", (now, pid))
        self.db.commit()

    def _row(self, r):
        d = dict(r)
        for k, default in (("metrics", {}), ("media", []), ("quoted", None), ("links", []), ("tags", []),
                           ("article", None), ("trans", None), ("marks", {})):
            d[k] = _j(d.get(k), default)
        d.pop("raw", None)
        return d

    def get_post(self, pid):
        r = self.db.execute(
            """SELECT p.*, a.username, a.name, a.avatar, a.description AS author_desc, a.followers, a.verified
               FROM posts p LEFT JOIN authors a ON a.id=p.author_id WHERE p.id=?""", (pid,)).fetchone()
        return self._row(r) if r else None

    def list_posts(self, status="todo", tag="", q="", sort="seq", offset=0, limit=60, group_tags=None):
        where, args = [], []
        if status in STATUSES:
            where.append("p.status=?")
            args.append(status)
        if tag:
            where.append("EXISTS (SELECT 1 FROM json_each(p.tags) WHERE json_each.value=?)")
            args.append(tag)
        if group_tags:
            where.append("EXISTS (SELECT 1 FROM json_each(p.tags) WHERE json_each.value IN (%s))"
                         % ",".join("?" * len(group_tags)))
            args += list(group_tags)
        for word in (q or "").split()[:5]:
            like = "%" + word.replace("%", "").replace("_", "") + "%"
            where.append("(p.text LIKE ? OR p.ai_title LIKE ? OR p.ai_summary LIKE ? OR p.note LIKE ? "
                         "OR a.username LIKE ? OR a.name LIKE ? OR p.links LIKE ? OR p.quoted LIKE ? "
                         "OR p.article LIKE ? OR p.trans LIKE ?)")
            args += [like] * 10
        order = {
            "seq": "p.seq DESC",
            "created": "p.created_at DESC",
            "likes": "CAST(json_extract(p.metrics,'$.like_count') AS INTEGER) DESC",
            "oldest": "p.seq ASC",
        }.get(sort, "p.seq DESC")
        sql = ("SELECT p.*, a.username, a.name, a.avatar FROM posts p LEFT JOIN authors a ON a.id=p.author_id "
               + ("WHERE " + " AND ".join(where) if where else "") + f" ORDER BY {order} LIMIT ? OFFSET ?")
        rows = [self._row(r) for r in self.db.execute(sql, args + [limit, offset])]
        for r in rows:            # 列表只要卡片用得上的，长文全文留给阅读页
            r["hl"], r["hl_n"] = mark_snippets(r.pop("marks", None))
            r["links"] = [{"title": x.get("title"), "site": x.get("site"), "url": x.get("url")} for x in r["links"]]
            a, t = r.get("article"), r.get("trans") or {}
            if a:
                r["article"] = {"title": a.get("title"), "preview": a.get("preview") or (a.get("text") or "")[:200],
                                "cover": a.get("cover")}
            r["trans"] = {"text": (t.get("text") or "")[:600], "article_title": t.get("article_title")} if t else None
        return rows

    def counts(self, status="all", cat_tags=None):
        """状态数字只算选中分类里的；分类数字只算选中状态里的（status×分类 两个方向互相跟随）。"""
        cw, ca = "", []
        if cat_tags:
            cw = "WHERE EXISTS (SELECT 1 FROM json_each(posts.tags) WHERE json_each.value IN (%s))" % ",".join("?" * len(cat_tags))
            ca = list(cat_tags)
        st = {r["status"]: r["n"] for r in self.db.execute(f"SELECT status, COUNT(*) n FROM posts {cw} GROUP BY status", ca)}
        sw, sa = ("WHERE posts.status=?", [status]) if status in STATUSES else ("", [])
        tags = {r["value"]: r["n"] for r in self.db.execute(
            f"""SELECT json_each.value AS value, COUNT(*) n FROM posts, json_each(posts.tags) {sw}
               GROUP BY json_each.value""", sa)}
        ai_wait = self.db.execute("SELECT COUNT(*) n FROM posts WHERE ai_at IS NULL").fetchone()["n"]
        return {"status": st, "tags": tags, "ai_pending": ai_wait,
                "total": sum(st.values())}

    def group_counts(self, groups, status="all"):
        """每个大类下有多少条（一条打了同组两个标签只算一次），只算选中状态里的。"""
        sw, sa = (" AND p.status=?", [status]) if status in STATUSES else ("", [])
        out = {}
        for g in groups:
            names = [t["name"] for t in g["tags"]]
            if not g["name"] or not names:
                continue
            out[g["name"]] = self.db.execute(
                "SELECT COUNT(*) n FROM posts p WHERE EXISTS "
                "(SELECT 1 FROM json_each(p.tags) WHERE json_each.value IN (%s))" % ",".join("?" * len(names)) + sw,
                names + sa).fetchone()["n"]
        return out

    def count_posts(self):
        return self.db.execute("SELECT COUNT(*) n FROM posts").fetchone()["n"]

    # ---------- authors ----------
    def missing_authors(self, ids):
        ids = {i for i in ids if i}
        if not ids:
            return []
        q = "SELECT id FROM authors WHERE id IN (%s)" % ",".join("?" * len(ids))
        have = {r["id"] for r in self.db.execute(q, list(ids))}
        return sorted(ids - have)

    def upsert_author(self, u, avatar):
        m = u.get("public_metrics") or {}
        self.db.execute(
            """INSERT INTO authors(id,username,name,description,avatar,followers,verified,raw,fetched_at)
               VALUES(?,?,?,?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET username=excluded.username,
               name=excluded.name, description=excluded.description, avatar=excluded.avatar,
               followers=excluded.followers, verified=excluded.verified, raw=excluded.raw,
               fetched_at=excluded.fetched_at""",
            (u["id"], u.get("username"), u.get("name"), u.get("description"), avatar,
             m.get("followers_count"), 1 if u.get("verified") else 0, json.dumps(u, ensure_ascii=False),
             int(time.time())))
        self.db.commit()

    def author_username(self, aid):
        r = self.db.execute("SELECT username FROM authors WHERE id=?", (aid,)).fetchone()
        return r["username"] if r else None

    # ---------- 费用估算（按 X 的规则：同一 UTC 日内同一资源只收一次） ----------
    def charge(self, kind, rids, unit):
        day = utc_day()
        new = 0
        for rid in rids:
            cur = self.db.execute("INSERT OR IGNORE INTO charged(day,rid) VALUES(?,?)", (day, f"{kind}:{rid}"))
            new += cur.rowcount
        if new:
            self.add_cost(kind, new, new * unit, commit=False)
        self.db.commit()
        return new

    def add_cost(self, kind, n, usd, commit=True):
        self.db.execute(
            """INSERT INTO costs(day,kind,n,usd) VALUES(?,?,?,?) ON CONFLICT(day,kind)
               DO UPDATE SET n=n+excluded.n, usd=usd+excluded.usd""", (utc_day(), kind, n, usd))
        if commit:
            self.db.commit()

    def prune_charged(self):
        self.db.execute("DELETE FROM charged WHERE day<?", (utc_day(time.time() - 3 * 86400),))
        self.db.commit()

    def cost_summary(self):
        today, month = utc_day(), utc_day()[:7]
        out = {"today": 0.0, "month": 0.0, "total": 0.0, "by_kind_month": {}}
        for r in self.db.execute("SELECT day, kind, n, usd FROM costs"):
            out["total"] += r["usd"]
            if r["day"] == today:
                out["today"] += r["usd"]
            if r["day"].startswith(month):
                out["month"] += r["usd"]
                k = out["by_kind_month"].setdefault(r["kind"], {"n": 0, "usd": 0.0})
                k["n"] += r["n"]
                k["usd"] += r["usd"]
        for k in ("today", "month", "total"):
            out[k] = round(out[k], 4)
        return out
