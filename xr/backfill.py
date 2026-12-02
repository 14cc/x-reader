"""补拉更早的收藏：python -m xr.backfill [最多看多少条，默认 800]

X 只给最近 800 条收藏。已经在库里的不会重复入库；新拉到的会照常下载图片、AI 打标签和翻译
（由运行中的服务在后台完成）。运行前先停掉服务，避免两边同时刷新登录凭据：
    systemctl stop x-reader && ./venv/bin/python -m xr.backfill 300; systemctl start x-reader
"""
import asyncio
import sys

import aiohttp

from .ai import AI
from .config import load_env
from .store import Store
from .sync import Syncer
from .xapi import XAPI


async def main(limit):
    env = load_env()
    store = Store()
    async with aiohttp.ClientSession() as session:
        xapi = XAPI(env, session, store)
        syncer = Syncer(store, xapi, AI(env, session, store), env, session)
        await syncer.run(full=True, max_posts=limit)
    err = store.get("last_error")
    print(f"看了最近 {limit} 条以内的收藏，新入库 {store.get('last_new')} 条" + (f"；出错：{err}" if err else ""))


if __name__ == "__main__":
    asyncio.run(main(int(sys.argv[1]) if len(sys.argv) > 1 else 800))
