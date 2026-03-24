#!/usr/bin/env python3
"""Разовая рассылка всем user_id из БД Bot2 (profiles, ozon_ids, products, barcode_scans)."""
import asyncio
import logging
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "Bot2"))

from bot.config import BOT_TOKEN  # noqa: E402
from bot.database import get_connection  # noqa: E402

TEXT = (
    "Всем добрый день! Вчера в связи с сбоем Telegram не было возможности регистрации заявок. "
    "Если у Вас есть штрихкод, отправьте его в бот. На данный момент все работает в штатном режиме.\n"
    "Так же добавлена функция выбора адреса доставки:\n"
    "1. Площадь Комсомольская 4\n"
    "2. Ул. Кольцевая 16\n\n"
    "Спасибо за понимание! Хорошего дня!"
)


async def main() -> None:
    with get_connection() as conn:
        rows = conn.execute(
            """
            SELECT user_id FROM profiles
            UNION SELECT user_id FROM ozon_ids
            UNION SELECT user_id FROM products
            UNION SELECT user_id FROM barcode_scans
            """
        ).fetchall()
    user_ids = sorted({int(r[0]) for r in rows})
    logging.info("Рассылка: получателей=%s", len(user_ids))

    from aiogram import Bot

    bot = Bot(token=BOT_TOKEN)
    ok = 0
    fail = 0
    try:
        for uid in user_ids:
            try:
                await bot.send_message(chat_id=uid, text=TEXT)
                ok += 1
            except Exception as exc:
                logging.warning("Не отправлено user_id=%s: %s", uid, exc)
                fail += 1
            await asyncio.sleep(0.05)
    finally:
        await bot.session.close()
    logging.info("Готово: отправлено=%s ошибок=%s", ok, fail)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    asyncio.run(main())
