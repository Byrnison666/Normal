import asyncio
import atexit
import fcntl
import logging
import os
from pathlib import Path

from aiohttp import ClientTimeout
from aiogram import Bot, Dispatcher
from aiogram.client.session.aiohttp import AiohttpSession

from bot.admin import router as admin_router
from bot.config import BOT_TOKEN
from bot.database import init_db
from bot.handlers import router

_LOCK_FD = None


def _acquire_single_instance_lock():
    global _LOCK_FD
    lock_path = Path(__file__).resolve().parent.parent / ".bot.lock"
    _LOCK_FD = open(lock_path, "w", encoding="utf-8")
    try:
        fcntl.flock(_LOCK_FD.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        raise RuntimeError("Bot is already running (lock file is busy)")
    _LOCK_FD.write(str(os.getpid()))
    _LOCK_FD.flush()

    def _release():
        if _LOCK_FD is not None:
            try:
                fcntl.flock(_LOCK_FD.fileno(), fcntl.LOCK_UN)
            except OSError:
                pass
            _LOCK_FD.close()

    atexit.register(_release)


async def main():
    _acquire_single_instance_lock()
    init_db()
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s"
    )

    # Avoid long stalls on Telegram network issues (timeouts/disconnects).
    session = AiohttpSession(timeout=ClientTimeout(total=20))
    bot = Bot(token=BOT_TOKEN, session=session)
    await bot.delete_webhook(drop_pending_updates=False)
    dp = Dispatcher()

    dp.include_router(admin_router)
    dp.include_router(router)

    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())