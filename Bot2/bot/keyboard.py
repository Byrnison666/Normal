from aiogram.types import (
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    KeyboardButton,
    ReplyKeyboardMarkup,
    ReplyKeyboardRemove,
)


def main_menu() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        keyboard=[
            # Главное действие — зелёная кнопка (style="success" в Bot API)
            [KeyboardButton(text="Зарегистрировать заказ", style="success")],
            [
                KeyboardButton(text="Инструкция"),
                KeyboardButton(text="Памятка"),
            ],
            [KeyboardButton(text="Адрес доставки")],
            [KeyboardButton(text="Поддержка")],
        ],
        resize_keyboard=True,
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
