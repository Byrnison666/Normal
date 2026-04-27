import asyncio
import atexit
import fcntl
import logging
import os
from pathlib import Path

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

    # Telegram connectivity can be unstable; keep the service alive and retry.
    while True:
        # aiogram expects session.timeout to be an int (seconds) for polling math.
        session = AiohttpSession()
        session.timeout = 20
        bot = Bot(token=BOT_TOKEN, session=session)

        dp = Dispatcher()
        dp.include_router(admin_router)
        dp.include_router(router)

        try:
            try:
                await bot.delete_webhook(drop_pending_updates=False)
            except Exception:
                logging.exception("Failed to delete webhook; continuing with polling")

            await dp.start_polling(bot)
            return
        except Exception:
            logging.exception("Polling crashed; retrying in 5 seconds")
            await asyncio.sleep(5)
        finally:
            await bot.session.close()


if __name__ == "__main__":
    asyncio.run(main())