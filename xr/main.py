"""入口：python -m xr.main"""
import asyncio
import logging

import aiohttp
from aiohttp import web

from .ai import AI
from .config import load_env
from .store import Store
from .sync import Syncer
from .web import Web
from .xapi import XAPI

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
log = logging.getLogger("xr")


async def main():
    env = load_env()
    store = Store()
    session = aiohttp.ClientSession()
    xapi = XAPI(env, session, store)
    ai = AI(env, session, store)
    syncer = Syncer(store, xapi, ai, env, session)
    site_web = Web(store, xapi, syncer, ai, env)

    runner = web.AppRunner(site_web.app(), access_log=None)
    await runner.setup()
    await web.TCPSite(runner, env["BIND"], int(env["PORT"])).start()
    if env["BIND"] not in ("127.0.0.1", "localhost", "::1") and not env.get("APP_PASSWORD"):
        log.warning("监听的是 %s 且没有设置 APP_PASSWORD：请确认前面有反向代理加了登录，否则任何人都能看到你的收藏", env["BIND"])
    log.info("网页已启动 http://%s:%s（X %s，AI %s）", env["BIND"], env["PORT"],
             "已连接" if xapi.connected else "未连接", "开" if ai.enabled else "关")
    tasks = [asyncio.create_task(syncer.scheduler()), asyncio.create_task(syncer.worker())]
    try:
        await asyncio.gather(*tasks)
    finally:
        await runner.cleanup()
        await session.close()


if __name__ == "__main__":
    asyncio.run(main())
