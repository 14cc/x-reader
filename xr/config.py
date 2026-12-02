"""读取 .env 和 tags.json。所有可调的东西都在这两个文件里。"""
import json
import os
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
DATA = Path(os.environ.get("XR_DATA") or BASE / "data")
MEDIA = DATA / "media"
DB_FILE = DATA / "x-reader.db"
TOKEN_FILE = DATA / "token.json"
STATIC = Path(__file__).resolve().parent / "static"
ENV_FILE = BASE / ".env"
TAGS_FILE = BASE / "tags.json"

ENV_KEYS = ("X_CLIENT_ID", "X_CLIENT_SECRET", "OPENROUTER_API_KEY", "MODEL_TAG", "BIND", "PORT",
            "PUBLIC_URL", "SYNC_MINUTES", "FIRST_SYNC_MAX", "APP_USER", "APP_PASSWORD")

DEFAULTS = {
    "MODEL_TAG": "anthropic/claude-haiku-5.5",
    # 默认只监听本机；放到公网请用 Caddy/Nginx 反代，并设置登录（见 docs/setup.md）
    "BIND": "127.0.0.1",
    "PORT": "8092",
    "PUBLIC_URL": "http://localhost:8092",
    "SYNC_MINUTES": "15",
}

DEFAULT_TAGS = ["交易", "加密", "AI", "工具", "开发", "网络/服务器", "商业", "生活", "其他"]


def load_env():
    env = dict(DEFAULTS)
    if ENV_FILE.exists():
        for line in ENV_FILE.read_text().splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                if v.strip():
                    env[k.strip()] = v.strip()
    env.update({k: v for k, v in os.environ.items() if k in ENV_KEYS and v})
    return env


def load_tag_config():
    """返回 {"groups": [{"name": 大类, "tags": [{"name": 细分, "desc": 说明}]}], "fallback": 兜底标签}。
    tags.json 也兼容老格式（一个字符串列表 = 一个没有大类的组）。"""
    raw = None
    if TAGS_FILE.exists():
        raw = json.loads(TAGS_FILE.read_text(encoding="utf-8"))
    if isinstance(raw, dict) and raw.get("groups"):
        groups = [{"name": str(g["name"]),
                   "tags": [{"name": str(t["name"]) if isinstance(t, dict) else str(t),
                             "desc": (t.get("desc") or "") if isinstance(t, dict) else ""} for t in g["tags"]]}
                  for g in raw["groups"]]
        fallback = str(raw.get("fallback") or groups[-1]["tags"][-1]["name"])
    else:
        names = [str(t) for t in raw] if isinstance(raw, list) and raw else list(DEFAULT_TAGS)
        groups = [{"name": "", "tags": [{"name": n, "desc": ""} for n in names]}]
        fallback = "其他" if "其他" in names else names[-1]
    return {"groups": groups, "fallback": fallback}


def load_tags():
    """所有细分标签名（扁平列表）。"""
    return [t["name"] for g in load_tag_config()["groups"] for t in g["tags"]]
