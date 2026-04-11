from aiogram.types import (
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    KeyboardButton,
    ReplyKeyboardMarkup,
    ReplyKeyboardRemove,
)

from bot.database import ORDER_STATUSES


def main_menu() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        keyboard=[
            [KeyboardButton(text="Зарегистрировать заказ", style="success")],
            [
                KeyboardButton(text="Инструкция"),
                KeyboardButton(text="Памятка"),
            ],
            [KeyboardButton(text="Мой профиль")],
            [KeyboardButton(text="Адрес доставки")],
            [KeyboardButton(text="Поддержка")],
        ],
        resize_keyboard=True,
    )


def profile_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="Изменить ФИО", callback_data="profile:edit_fio")],
            [InlineKeyboardButton(text="Изменить телефон", callback_data="profile:edit_phone")],
            [InlineKeyboardButton(text="Изменить адрес", callback_data="profile:edit_address")],
        ]
    )


def hide_keyboard() -> ReplyKeyboardRemove:
    return ReplyKeyboardRemove()


def delivery_address_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="Площадь Комсомольская 4",
                    callback_data="deladdr:1",
                )
            ],
            [
                InlineKeyboardButton(
                    text="ул. Кольцевая 16",
                    callback_data="deladdr:2",
                )
            ],
        ]
    )


def confirmation_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="Да", callback_data="confirm")],
            [
                InlineKeyboardButton(text="Изменить ФИО", callback_data="edit_name"),
                InlineKeyboardButton(text="Телефон", callback_data="edit_phone"),
                InlineKeyboardButton(text="Заказ", callback_data="edit_order"),
            ],
        ]
    )


def admin_menu_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="📋 Все заказы", callback_data="adm:orders:all:0")],
            [InlineKeyboardButton(text="🚚 В пути", callback_data="adm:orders:in_transit:0")],
            [InlineKeyboardButton(text="📦 Прибыли", callback_data="adm:orders:arrived:0")],
        ]
    )


def order_list_keyboard(
    orders: list[dict], status_filter: str, offset: int, total: int, page_size: int = 10
) -> InlineKeyboardMarkup:
    buttons: list[list[InlineKeyboardButton]] = []
    for o in orders:
        label = ORDER_STATUSES.get(o["status"], o["status"])
        fio_short = (o["fio"] or "—")[:20]
        buttons.append([
            InlineKeyboardButton(
                text=f"#{o['id']} {fio_short} [{label}]",
                callback_data=f"adm:ord:{o['id']}",
            )
        ])
    nav = []
    if offset > 0:
        nav.append(InlineKeyboardButton(text="⬅️", callback_data=f"adm:orders:{status_filter}:{offset - page_size}"))
    if offset + page_size < total:
        nav.append(InlineKeyboardButton(text="➡️", callback_data=f"adm:orders:{status_filter}:{offset + page_size}"))
    if nav:
        buttons.append(nav)
    buttons.append([InlineKeyboardButton(text="« Админ-меню", callback_data="adm:menu")])
    return InlineKeyboardMarkup(inline_keyboard=buttons)


def order_detail_keyboard(order_id: int, current_status: str) -> InlineKeyboardMarkup:
    buttons: list[list[InlineKeyboardButton]] = []
    if current_status == "in_transit":
        buttons.append([
            InlineKeyboardButton(
                text="📬 Посылка прибыла — уведомить",
                callback_data=f"adm:notify:{order_id}",
            )
        ])
    elif current_status == "arrived":
        buttons.append([
            InlineKeyboardButton(text="✅ Выдана", callback_data=f"adm:issued:{order_id}")
        ])
        buttons.append([
            InlineKeyboardButton(text="🚚 Вернуть «В пути»", callback_data=f"adm:status:{order_id}:in_transit")
        ])
    buttons.append([InlineKeyboardButton(text="« Назад к списку", callback_data="adm:orders:all:0")])
    return InlineKeyboardMarkup(inline_keyboard=buttons)
