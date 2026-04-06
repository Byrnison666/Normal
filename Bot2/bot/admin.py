"""Админ-панель: управление заказами, смена статусов, уведомления."""
import logging

from aiogram import F, Router
from aiogram.filters import Command
from aiogram.types import CallbackQuery, Message
from html import escape

from bot.config import ADMIN_ID
from bot.database import (
    ORDER_STATUSES,
    count_orders,
    delete_order,
    get_order,
    get_orders_page,
    update_order_status,
)
from bot.keyboard import admin_menu_keyboard, order_detail_keyboard, order_list_keyboard

router = Router()
logger = logging.getLogger(__name__)

PAGE_SIZE = 10


def _is_admin(user_id: int) -> bool:
    return user_id == ADMIN_ID


@router.message(Command("admin"))
async def cmd_admin(message: Message):
    if not _is_admin(message.from_user.id):
        return
    await message.answer("🔧 <b>Админ-панель</b>", parse_mode="HTML", reply_markup=admin_menu_keyboard())


@router.callback_query(F.data == "adm:menu")
async def cb_admin_menu(query: CallbackQuery):
    if not _is_admin(query.from_user.id):
        await query.answer("Нет доступа", show_alert=True)
        return
    await query.answer()
    await query.message.edit_text("🔧 <b>Админ-панель</b>", parse_mode="HTML", reply_markup=admin_menu_keyboard())


@router.callback_query(F.data.startswith("adm:orders:"))
async def cb_order_list(query: CallbackQuery):
    if not _is_admin(query.from_user.id):
        await query.answer("Нет доступа", show_alert=True)
        return
    await query.answer()
    parts = query.data.split(":")
    status_filter = parts[2]
    offset = int(parts[3]) if len(parts) > 3 else 0
    if offset < 0:
        offset = 0

    db_status = status_filter if status_filter != "all" else None
    orders = get_orders_page(offset=offset, limit=PAGE_SIZE, status=db_status)
    total = count_orders(status=db_status)

    if not orders:
        label = ORDER_STATUSES.get(status_filter, "Все")
        await query.message.edit_text(
            f"Заказов не найдено (фильтр: {label}).",
            reply_markup=admin_menu_keyboard(),
        )
        return

    label = ORDER_STATUSES.get(status_filter, "Все")
    header = f"📋 <b>Заказы — {label}</b>  ({offset + 1}–{min(offset + PAGE_SIZE, total)} из {total})"
    await query.message.edit_text(
        header,
        parse_mode="HTML",
        reply_markup=order_list_keyboard(orders, status_filter, offset, total, PAGE_SIZE),
    )


@router.callback_query(F.data.startswith("adm:ord:"))
async def cb_order_detail(query: CallbackQuery):
    if not _is_admin(query.from_user.id):
        await query.answer("Нет доступа", show_alert=True)
        return
    await query.answer()
    order_id = int(query.data.split(":")[2])
    order = get_order(order_id)
    if not order:
        await query.message.edit_text("Заказ не найден.", reply_markup=admin_menu_keyboard())
        return

    status_label = ORDER_STATUSES.get(order["status"], order["status"])
    text = (
        f"📦 <b>Заказ #{order['id']}</b>\n\n"
        f"👤 ФИО: {escape(order['fio'] or '—')}\n"
        f"📱 Тел: {escape(order['phone'] or '—')}\n"
        f"📍 Адрес: {escape(order['delivery_address'] or '—')}\n"
        f"🔖 Штрихкод: {escape(order['barcode_value'] or '—')}\n"
        f"📊 Статус: <b>{status_label}</b>\n"
        f"📅 Создан: {order['created_at'][:16]}\n"
        f"🔄 Обновлён: {order['updated_at'][:16]}\n"
        f"🆔 User ID: {order['user_id']}"
    )
    await query.message.edit_text(
        text, parse_mode="HTML", reply_markup=order_detail_keyboard(order_id, order["status"])
    )


@router.callback_query(F.data.startswith("adm:status:"))
async def cb_change_status(query: CallbackQuery):
    if not _is_admin(query.from_user.id):
        await query.answer("Нет доступа", show_alert=True)
        return
    parts = query.data.split(":")
    order_id = int(parts[2])
    new_status = parts[3]
    if new_status not in ORDER_STATUSES:
        await query.answer("Неизвестный статус", show_alert=True)
        return

    update_order_status(order_id, new_status)
    await query.answer(f"Статус → {ORDER_STATUSES[new_status]}")

    order = get_order(order_id)
    if not order:
        await query.message.edit_text("Заказ не найден.", reply_markup=admin_menu_keyboard())
        return

    if new_status == "arrived":
        try:
            addr = order.get("delivery_address") or ""
            addr_line = f"\nАдрес получения: {addr}" if addr else ""
            await query.bot.send_message(
                order["user_id"],
                f"📬 Ваша посылка (заказ #{order_id}) прибыла!{addr_line}\n"
                f"Приходите за получением. Для получения назовите ФИО",
            )
            logger.info("Arrival notification sent to user_id=%s order=%s", order["user_id"], order_id)
        except Exception:
            logger.exception("Failed to send arrival notification user_id=%s", order["user_id"])

    status_label = ORDER_STATUSES.get(order["status"], order["status"])
    text = (
        f"📦 <b>Заказ #{order['id']}</b>\n\n"
        f"👤 ФИО: {escape(order['fio'] or '—')}\n"
        f"📱 Тел: {escape(order['phone'] or '—')}\n"
        f"📍 Адрес: {escape(order['delivery_address'] or '—')}\n"
        f"🔖 Штрихкод: {escape(order['barcode_value'] or '—')}\n"
        f"📊 Статус: <b>{status_label}</b>\n"
        f"📅 Создан: {order['created_at'][:16]}\n"
        f"🔄 Обновлён: {order['updated_at'][:16]}\n"
        f"🆔 User ID: {order['user_id']}"
    )
    await query.message.edit_text(
        text, parse_mode="HTML", reply_markup=order_detail_keyboard(order_id, order["status"])
    )


@router.callback_query(F.data.startswith("adm:issued:"))
async def cb_issued(query: CallbackQuery):
    if not _is_admin(query.from_user.id):
        await query.answer("Нет доступа", show_alert=True)
        return
    order_id = int(query.data.split(":")[2])
    order = get_order(order_id)
    if not order:
        await query.answer("Заказ не найден", show_alert=True)
        return
    delete_order(order_id)
    await query.answer(f"Заказ #{order_id} выдан и удалён")
    await query.message.edit_text(
        f"✅ Заказ #{order_id} отмечен как выданный и удалён из базы.",
        reply_markup=admin_menu_keyboard(),
    )


@router.callback_query(F.data.startswith("adm:notify:"))
async def cb_notify_arrived(query: CallbackQuery):
    if not _is_admin(query.from_user.id):
        await query.answer("Нет доступа", show_alert=True)
        return
    order_id = int(query.data.split(":")[2])
    order = get_order(order_id)
    if not order:
        await query.answer("Заказ не найден", show_alert=True)
        return

    update_order_status(order_id, "arrived")
    try:
        addr = order.get("delivery_address") or ""
        addr_line = f"\nАдрес получения: {addr}" if addr else ""
        await query.bot.send_message(
            order["user_id"],
            f"📬 Ваша посылка (заказ #{order_id}) прибыла!{addr_line}\n"
            f"Приходите за получением. Для получения назовите ФИО",
        )
        await query.answer("Уведомление отправлено")
        logger.info("Arrival notification sent to user_id=%s order=%s", order["user_id"], order_id)
    except Exception:
        logger.exception("Failed to send arrival notification user_id=%s", order["user_id"])
        await query.answer("Не удалось отправить уведомление", show_alert=True)

    order = get_order(order_id)
    status_label = ORDER_STATUSES.get(order["status"], order["status"])
    text = (
        f"📦 <b>Заказ #{order['id']}</b>\n\n"
        f"👤 ФИО: {escape(order['fio'] or '—')}\n"
        f"📱 Тел: {escape(order['phone'] or '—')}\n"
        f"📍 Адрес: {escape(order['delivery_address'] or '—')}\n"
        f"🔖 Штрихкод: {escape(order['barcode_value'] or '—')}\n"
        f"📊 Статус: <b>{status_label}</b>\n"
        f"📅 Создан: {order['created_at'][:16]}\n"
        f"🔄 Обновлён: {order['updated_at'][:16]}\n"
        f"🆔 User ID: {order['user_id']}"
    )
    await query.message.edit_text(
        text, parse_mode="HTML", reply_markup=order_detail_keyboard(order_id, order["status"])
    )
