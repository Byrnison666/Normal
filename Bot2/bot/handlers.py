import io
import logging
from datetime import datetime, timezone, timedelta
from html import escape

from typing import Any, Awaitable, Callable

from aiogram import BaseMiddleware, F, Router
from aiogram.filters import Command, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import BufferedInputFile, CallbackQuery, Message, TelegramObject
import zxingcpp
from PIL import Image, ImageEnhance, ImageFilter, ImageOps
from pyzbar import pyzbar

from bot.config import ADMIN_ID, GROUP_ID
from bot.database import (
    add_barcode_scan,
    backfill_orders_profile,
    create_order,
    get_order_by_barcode,
    get_profile,
    set_delivery_address,
    upsert_profile,
)
from bot.keyboard import delivery_address_keyboard, hide_keyboard, main_menu, profile_keyboard

router = Router()
logger = logging.getLogger(__name__)

DELIVERY_BY_KEY: dict[str, str] = {
    "1": "Площадь Комсомольская 4",
    "2": "ул. Кольцевая 16",
}


async def _prompt_choose_delivery(message: Message, lead_text: str) -> None:
    await message.answer(lead_text, reply_markup=hide_keyboard())
    await message.answer(
        "Нажмите кнопку с нужным адресом.",
        reply_markup=delivery_address_keyboard(),
    )


def _zxing_best(results: list):
    """Из результатов zxingcpp предпочитает QR, иначе первый."""
    for r in results:
        if r.format == zxingcpp.BarcodeFormat.QRCode:
            return r
    return results[0] if results else None


def _pyzbar_best(decoded: list):
    """Из результатов pyzbar предпочитает QR, иначе первый."""
    if not decoded:
        return None
    for item in decoded:
        if (getattr(item, "type", "") or "").upper() == "QRCODE":
            return item
    return decoded[0]


def _decode_robust(img: Image.Image) -> list:
    """Декодирует штрихкод/QR. Сначала zxingcpp (быстро, без предобработки), затем pyzbar с вариантами."""
    results = zxingcpp.read_barcodes(img)
    if results:
        return [("zxing", r) for r in results]

    w, h = img.size
    gray = ImageOps.grayscale(img)
    variants = [
        img, gray,
        ImageOps.autocontrast(gray),
        ImageOps.autocontrast(gray).filter(ImageFilter.SHARPEN),
        ImageEnhance.Contrast(gray).enhance(3.0),
    ]
    if max(w, h) < 2000:
        scaled = gray.resize((w * 2, h * 2), Image.LANCZOS)
        variants.append(scaled)
        variants.append(ImageOps.autocontrast(scaled))
    for v in variants:
        decoded = pyzbar.decode(v)
        if decoded:
            return [("pyzbar", item) for item in decoded]
    return []


def _pick_best(results: list):
    """Возвращает (engine, item) с приоритетом QR."""
    zxing_results = [(e, r) for e, r in results if e == "zxing"]
    pyzbar_results = [(e, r) for e, r in results if e == "pyzbar"]
    if zxing_results:
        best = _zxing_best([r for _, r in zxing_results])
        return ("zxing", best) if best else None
    if pyzbar_results:
        best = _pyzbar_best([r for _, r in pyzbar_results])
        return ("pyzbar", best) if best else None
    return None


def _get_code_text(engine: str, item) -> tuple[str, str]:
    """Возвращает (значение, метка) для результата."""
    if engine == "zxing":
        is_qr = item.format == zxingcpp.BarcodeFormat.QRCode
        return item.text, ("QR" if is_qr else "Штрихкод")
    else:
        is_qr = (getattr(item, "type", "") or "").upper() == "QRCODE"
        return item.data.decode("utf-8", errors="replace"), ("QR" if is_qr else "Штрихкод")


def _crop_to_barcode(img: Image.Image, results: list | None = None) -> Image.Image:
    """Обрезает вокруг найденного кода с полями ~12% от размера кода."""
    if results is None:
        results = _decode_robust(img)
    picked = _pick_best(results)
    if picked is None:
        return img
    engine, item = picked
    if engine == "zxing":
        p = item.position
        xs = [p.top_left.x, p.top_right.x, p.bottom_left.x, p.bottom_right.x]
        ys = [p.top_left.y, p.top_right.y, p.bottom_left.y, p.bottom_right.y]
        bx1, bx2 = min(xs), max(xs)
        by1, by2 = min(ys), max(ys)
    else:
        r = item.rect
        bx1, by1 = r.left, r.top
        bx2, by2 = r.left + r.width, r.top + r.height
    bw, bh = max(1, bx2 - bx1), max(1, by2 - by1)
    mx = max(12, (bw + 7) // 8)
    my = max(12, (bh + 7) // 8)
    x1 = max(0, bx1 - mx)
    y1 = max(0, by1 - my)
    x2 = min(img.width, bx2 + mx)
    y2 = min(img.height, by2 + my)
    if x2 <= x1 or y2 <= y1:
        return img
    return img.crop((x1, y1, x2, y2))

INSTRUCTION_TEXT = (
    "‼️‼️ <b>ВНИМАНИЕ</b> ‼️‼️\n"
    "Оформление заказа до 18:00\n\n"
    "📦 <b>Как получить заказ?</b>\n\n"
    "🛒 1. На сайте ozon.ru оформить и оплатить заказ, выбрав ПВЗ: Ростовская область, г. Донецк, ул. Казакова 68\n\n"
    "📸 2. Когда ваш заказ в личном кабинете OZON приобретет статус «Доставлен в пункт выдачи», сделайте скрин-шот штрих-кода для выдачи товара и заполните заявку нажав «Зарегистрировать заказ».\n\n"
    "✅ 3. При успешном распознании штрих-кода должно написать: «Заявка успешно оформлена»\n\n"
    "🚚 4. Доставка осуществляется не более суток.\n\n"
    "📦 5. Для получения заказа нужно назвать номер телефона, который вы указали в боте, и также назвать фамилию."
)

SUPPORT_TEXT = "📞 <b>Поддержка</b>\n\nСвяжитесь: @ReOr6"

PAMYATKA_TEXT = (
    "📋 <b>Памятка</b>\n"
    "<b>Невозвратный и неотказной товар</b>\n\n"
    "Невозвратный товар надлежащего качества нельзя вернуть или обменять после покупки. "
    "Условия связаны с требованиями к безопасности, гигиеническим стандартам или техническим характеристикам.\n\n"
    "От неотказного товара надлежащего качества нельзя отказаться после оформления заказа. "
    "К таким товарам относятся скоропортящиеся продукты и вещи, которые не подлежат возврату из-за требований безопасности или санитарных стандартов.\n\n"
    "<b>Категория невозвратных товаров:</b>\n"
    "• Парфюмерно-косметические товары\n"
    "• Постельное белье\n"
    "• Предметы личной гигиены\n"
    "• Товары 18+\n"
    "• Нижнее и чулочно-носочное белье\n"
    "• Ювелирные изделия\n"
    "• Печатные издания: книги, брошюры, альбомы, ноты, календари, буклеты\n"
    "• Смартфоны, ноутбуки\n"
    "• Продукты питания\n"
    "• БАДы и лекарственные препараты\n"
    "• Бытовая химия и агрохимикаты\n"
    "• Корма для животных\n\n"
    "<b>Технически сложные товары</b>\n"
    "Среди неотказных товаров есть отдельная категория — технически сложные. "
    "Это товары длительного пользования с минимум двумя функциями и сложным внутренним устройством. "
    "У таких товаров есть инструкция по эксплуатации, правила безопасного использования и гарантийный срок.\n\n"
    "<b>Категории технически сложных товаров:</b>\n"
    "• Мобильные телефоны с сенсорным экраном\n"
    "• Часы с двумя и более функциями\n"
    "• Компьютеры\n"
    "• Ноутбуки\n"
    "• Цифровые фото- и видеокамеры\n"
    "• Холодильники\n"
    "• Электроплиты и другие электробытовые приборы\n\n"
    "Так как выдача происходит по системе в Донецке, все перечисленные товары являются невозвратными, "
    "поэтому когда на пункт приходит бракованный или ненадлежащего качества товар или он просто не понравился по какой-либо причине, "
    "мы не несём никакой ответственности и не можем взять его на возврат.\n\n"
    "Сбор кодов доступен с 00:00 до 18:00"
)


class OrderForm(StatesGroup):
    fio = State()
    phone = State()
    address = State()
    screenshot = State()


class ProfileForm(StatesGroup):
    fio = State()
    phone = State()
    address = State()


class EditProfileForm(StatesGroup):
    fio = State()
    phone = State()


class ProfileRequiredMiddleware(BaseMiddleware):
    """Блокирует доступ к боту, пока профиль не заполнен (ФИО + телефон + адрес)."""

    async def __call__(
        self,
        handler: Callable[[TelegramObject, dict[str, Any]], Awaitable[Any]],
        event: TelegramObject,
        data: dict[str, Any],
    ) -> Any:
        user = data.get("event_from_user")
        if not user:
            return await handler(event, data)

        if user.id == ADMIN_ID:
            return await handler(event, data)

        if isinstance(event, Message) and event.text and event.text.strip().startswith("/start"):
            return await handler(event, data)

        if isinstance(event, CallbackQuery) and event.data and event.data.startswith("deladdr:"):
            return await handler(event, data)

        state: FSMContext | None = data.get("state")
        if state:
            current = await state.get_state()
            if current and current.startswith("ProfileForm:"):
                return await handler(event, data)

        profile = get_profile(user.id)
        fio = (profile.get("fio") or "").strip() if profile else ""
        phone = (profile.get("phone") or "").strip() if profile else ""
        address = (profile.get("delivery_address") or "").strip() if profile else ""

        if fio and phone and address:
            return await handler(event, data)

        if isinstance(event, CallbackQuery):
            await event.answer()

        target = event if isinstance(event, Message) else (
            event.message if isinstance(event, CallbackQuery) else None
        )
        if not target or not state:
            return

        if not fio:
            await state.set_state(ProfileForm.fio)
            await target.answer(
                "Для использования бота заполните профиль.\n\n"
                "Введите ФИО (Фамилия Имя Отчество):",
                reply_markup=hide_keyboard(),
            )
        elif not phone:
            await state.set_state(ProfileForm.phone)
            await target.answer(
                "Введите номер телефона:",
                reply_markup=hide_keyboard(),
            )
        else:
            await state.set_state(ProfileForm.address)
            await _prompt_choose_delivery(target, "Выберите адрес доставки:")


router.message.outer_middleware(ProfileRequiredMiddleware())
router.callback_query.outer_middleware(ProfileRequiredMiddleware())


def _send_with_menu(msg: Message, text: str):
    return msg.answer(text, reply_markup=main_menu(), parse_mode="HTML")


START_TEXT = (
    "Приветствую 👋\n"
    "Я Ваш виртуальный помощник, предназначенный для управления доставкой заказов в ЛНР.\n\n"
    "Мы доставим ваш заказ в кратчайший срок, предоставим возможность проверить товар при получении.\n"
    "Также вы сможете отказаться от получения по любой причине, и площадка вернет деньги.\n\n"
    "Выберите действие:"
)

# --- /start ---
@router.message(CommandStart())
async def cmd_start(message: Message, state: FSMContext):
    await state.clear()
    profile = get_profile(message.from_user.id)
    fio = (profile.get("fio") or "").strip() if profile else ""
    phone = (profile.get("phone") or "").strip() if profile else ""
    address = (profile.get("delivery_address") or "").strip() if profile else ""
    if fio and phone and address:
        await message.answer(START_TEXT, reply_markup=main_menu())
        return
    if fio and phone:
        await state.set_state(ProfileForm.address)
        await _prompt_choose_delivery(
            message, "Приветствую 👋\n\nДля завершения регистрации выберите адрес доставки:"
        )
        return
    await state.set_state(ProfileForm.fio)
    await message.answer(
        "Приветствую 👋\n\nДля оформления заказов укажите ФИО (Фамилия Имя Отчество):",
        reply_markup=hide_keyboard(),
    )


_MSK = timezone(timedelta(hours=3))
_AFTER_18_WARNING = (
    "⚠️ При регистрации заказа в боте после 18:00 "
    "дата доставки в ЛНР переносится на послезавтра."
)


async def _warn_if_after_18(message: Message) -> None:
    hour = datetime.now(_MSK).hour
    if hour >= 18 or hour < 6:
        await message.answer(_AFTER_18_WARNING)


_QR_NIGHT_BLOCK = (
    "⚠️ WB код действует только до 23:59, скиньте код после 00:00 пожалуйста, "
    "чтобы не дублировать код."
)


def _is_qr_blocked_time() -> bool:
    hour = datetime.now(_MSK).hour
    return 18 <= hour <= 23


# --- Зарегистрировать заказ ---
@router.message(F.text == "Зарегистрировать заказ")
async def btn_register_order(message: Message, state: FSMContext):
    await _warn_if_after_18(message)
    await state.clear()
    profile = get_profile(message.from_user.id)
    fio = (profile.get("fio") or "").strip() if profile else ""
    phone = (profile.get("phone") or "").strip() if profile else ""
    if fio and phone:
        saved_addr = (profile.get("delivery_address") or "").strip() if profile else ""
        if saved_addr:
            await state.update_data(fio=fio, phone=phone, delivery_address=saved_addr)
            await state.set_state(OrderForm.screenshot)
            await message.answer(
                "Скиньте скриншот штрихкода или QR-кода с экрана выдачи заказа.",
                reply_markup=hide_keyboard(),
            )
            return
        await state.update_data(fio=fio, phone=phone)
        await state.set_state(OrderForm.address)
        await _prompt_choose_delivery(message, "Выберите адрес доставки.")
        return
    await state.set_state(OrderForm.fio)
    await message.answer(
        "Оформление заявки.\n\nШаг 1 из 4: введите ФИО.",
        reply_markup=hide_keyboard(),
    )


@router.message(ProfileForm.fio, F.text)
async def profile_fio(message: Message, state: FSMContext):
    fio = (message.text or "").strip()
    if len(fio.split()) < 2:
        await message.answer("Введите ФИО полностью (Фамилия Имя Отчество)")
        return
    await state.update_data(fio=fio)
    await state.set_state(ProfileForm.phone)
    await message.answer("Введите номер телефона:")


@router.message(ProfileForm.phone, F.text)
async def profile_phone(message: Message, state: FSMContext):
    phone = (message.text or "").strip()
    allowed = set("+0123456789()- ")
    if not phone or any(ch not in allowed for ch in phone):
        await message.answer("Введите корректный номер телефона, например +79991234567")
        return
    if sum(ch.isdigit() for ch in phone) < 10:
        await message.answer("Номер слишком короткий")
        return
    data = await state.get_data()
    upsert_profile(message.from_user.id, data["fio"], phone)
    backfill_orders_profile(message.from_user.id, data["fio"], phone)
    await state.set_state(ProfileForm.address)
    await _prompt_choose_delivery(message, "Отлично! Теперь выберите адрес доставки:")


@router.callback_query(F.data.startswith("deladdr:"))
async def cb_delivery_address(query: CallbackQuery, state: FSMContext):
    if query.data is None or query.from_user is None:
        await query.answer("Ошибка", show_alert=True)
        return
    key = query.data.split(":", 1)[-1]
    label = DELIVERY_BY_KEY.get(key)
    if not label:
        await query.answer("Неизвестный адрес", show_alert=True)
        return
    set_delivery_address(query.from_user.id, label)
    await query.answer("Сохранено")
    msg = query.message
    if msg:
        try:
            await msg.edit_reply_markup(reply_markup=None)
        except Exception:
            pass
    chat_id = msg.chat.id if msg else query.from_user.id
    current_state = await state.get_state()
    if current_state == ProfileForm.address.state:
        await state.clear()
        await query.bot.send_message(
            chat_id,
            f"Регистрация завершена! Адрес доставки: {label}\n\n"
            "Теперь вы можете пользоваться ботом.",
            reply_markup=main_menu(),
        )
        return
    if current_state == OrderForm.address.state:
        await state.update_data(delivery_address=label)
        await state.set_state(OrderForm.screenshot)
        await query.bot.send_message(
            chat_id,
            "Адрес сохранён. Скиньте скриншот штрихкода или QR-кода с экрана выдачи заказа.",
            reply_markup=hide_keyboard(),
        )
        return
    await query.bot.send_message(
        chat_id,
        f"Адрес доставки сохранён:\n{label}",
        reply_markup=main_menu(),
    )


@router.message(ProfileForm.address, F.text)
async def profile_address_text_fallback(message: Message):
    await message.answer(
        "Выберите адрес кнопкой под сообщением «Нажмите кнопку с нужным адресом».",
    )


@router.message(ProfileForm.address, F.photo)
async def profile_address_photo_fallback(message: Message):
    await message.answer(
        "Сначала выберите адрес доставки кнопкой ниже.",
    )


@router.message(OrderForm.address, F.text)
async def order_address_text_fallback(message: Message):
    await message.answer(
        "Выберите адрес кнопкой под сообщением «Нажмите кнопку с нужным адресом».",
    )


@router.message(OrderForm.address, F.photo)
async def order_address_photo_fallback(message: Message):
    await message.answer(
        "Сначала выберите адрес доставки кнопкой ниже, затем отправьте скриншот штрихкода.",
    )


# --- Адрес доставки (меню) ---
@router.message(F.text == "Адрес доставки")
async def btn_delivery_settings(message: Message, state: FSMContext):
    await state.clear()
    profile = get_profile(message.from_user.id)
    fio = (profile.get("fio") or "").strip() if profile else ""
    phone = (profile.get("phone") or "").strip() if profile else ""
    if not fio or not phone:
        await message.answer(
            "Сначала укажите ФИО и телефон: перезапустите бота командой /start.",
            reply_markup=main_menu(),
        )
        return
    current = (profile.get("delivery_address") or "").strip() if profile else ""
    if current:
        lead = f"Текущий адрес доставки:\n{current}\n\nЧтобы изменить, выберите другой адрес:"
    else:
        lead = "Адрес доставки ещё не выбран. Выберите вариант:"
    await _prompt_choose_delivery(message, lead)


# --- Мой профиль ---
@router.message(F.text == "Мой профиль")
async def btn_my_profile(message: Message, state: FSMContext):
    await state.clear()
    profile = get_profile(message.from_user.id)
    fio = (profile.get("fio") or "—") if profile else "—"
    phone = (profile.get("phone") or "—") if profile else "—"
    address = (profile.get("delivery_address") or "—") if profile else "—"
    text = (
        "👤 <b>Мой профиль</b>\n\n"
        f"ФИО: {escape(fio)}\n"
        f"Телефон: {escape(phone)}\n"
        f"Адрес доставки: {escape(address)}"
    )
    await message.answer(text, parse_mode="HTML", reply_markup=profile_keyboard())


@router.callback_query(F.data == "profile:edit_fio")
async def cb_edit_fio(query: CallbackQuery, state: FSMContext):
    await query.answer()
    await state.set_state(EditProfileForm.fio)
    if query.message:
        try:
            await query.message.edit_reply_markup(reply_markup=None)
        except Exception:
            pass
    await query.message.answer(
        "Введите новое ФИО (Фамилия Имя Отчество):",
        reply_markup=hide_keyboard(),
    )


@router.callback_query(F.data == "profile:edit_phone")
async def cb_edit_phone(query: CallbackQuery, state: FSMContext):
    await query.answer()
    await state.set_state(EditProfileForm.phone)
    if query.message:
        try:
            await query.message.edit_reply_markup(reply_markup=None)
        except Exception:
            pass
    await query.message.answer(
        "Введите новый номер телефона:",
        reply_markup=hide_keyboard(),
    )


@router.callback_query(F.data == "profile:edit_address")
async def cb_edit_address(query: CallbackQuery, state: FSMContext):
    await query.answer()
    if query.message:
        try:
            await query.message.edit_reply_markup(reply_markup=None)
        except Exception:
            pass
    chat_id = query.message.chat.id if query.message else query.from_user.id
    await query.bot.send_message(
        chat_id,
        "Выберите новый адрес доставки:",
        reply_markup=delivery_address_keyboard(),
    )


@router.message(EditProfileForm.fio, F.text)
async def edit_profile_fio(message: Message, state: FSMContext):
    fio = (message.text or "").strip()
    if len(fio.split()) < 2:
        await message.answer("Введите ФИО полностью (Фамилия Имя Отчество)")
        return
    profile = get_profile(message.from_user.id)
    phone = (profile.get("phone") or "") if profile else ""
    upsert_profile(message.from_user.id, fio, phone)
    await state.clear()
    await message.answer(
        f"✅ ФИО обновлено: {escape(fio)}",
        parse_mode="HTML",
        reply_markup=main_menu(),
    )


@router.message(EditProfileForm.phone, F.text)
async def edit_profile_phone(message: Message, state: FSMContext):
    phone = (message.text or "").strip()
    allowed = set("+0123456789()- ")
    if not phone or any(ch not in allowed for ch in phone):
        await message.answer("Введите корректный номер телефона, например +79991234567")
        return
    if sum(ch.isdigit() for ch in phone) < 10:
        await message.answer("Номер слишком короткий")
        return
    profile = get_profile(message.from_user.id)
    fio = (profile.get("fio") or "") if profile else ""
    upsert_profile(message.from_user.id, fio, phone)
    await state.clear()
    await message.answer(
        f"✅ Телефон обновлён: {escape(phone)}",
        parse_mode="HTML",
        reply_markup=main_menu(),
    )


# --- Инструкция ---
@router.message(F.text == "Инструкция")
async def btn_instruction(message: Message, state: FSMContext):
    await state.clear()
    await _send_with_menu(message, INSTRUCTION_TEXT)


# --- Памятка ---
@router.message(F.text == "Памятка")
async def btn_pamyatka(message: Message, state: FSMContext):
    await state.clear()
    await _send_with_menu(message, PAMYATKA_TEXT)


# --- Поддержка ---
@router.message(F.text == "Поддержка")
async def btn_support(message: Message, state: FSMContext):
    await state.clear()
    await _send_with_menu(message, SUPPORT_TEXT)


# --- Сканирование штрихкода (порядок важен: OrderForm.screenshot до F.photo) ---
@router.message(OrderForm.screenshot, F.photo)
async def get_order_screenshot(message: Message, state: FSMContext):
    data = await state.get_data()
    fio = (data.get("fio") or "").strip()
    phone = (data.get("phone") or "").strip()
    delivery = (data.get("delivery_address") or "").strip()
    if not delivery:
        prof = get_profile(message.from_user.id)
        delivery = (prof.get("delivery_address") or "").strip() if prof else ""

    username = f"@{message.from_user.username}" if message.from_user.username else "нет"

    photo = message.photo[-1]
    # Keep the handler responsive even during Telegram outages.
    photo_bytes = await message.bot.download(photo, timeout=20)
    barcode_value = None
    barcode_label = None

    if not photo_bytes:
        await message.answer(
            "❌ Не удалось загрузить фото. Отправьте скриншот ещё раз.",
            reply_markup=hide_keyboard(),
        )
        return

    photo_bytes.seek(0)
    filename = "screenshot.png"
    try:
        img = Image.open(photo_bytes).convert("RGB")
        decoded = _decode_robust(img)
        picked = _pick_best(decoded)
        if picked is not None:
            barcode_value, barcode_label = _get_code_text(*picked)
        img = _crop_to_barcode(img, decoded)
        out = io.BytesIO()
        img.save(out, format="PNG")
        out.seek(0)
        payload = out.getvalue()
    except Exception:
        photo_bytes.seek(0)
        payload = photo_bytes.getvalue()
        filename = "screenshot.jpg"

    if barcode_label == "QR" and _is_qr_blocked_time():
        await message.answer(_QR_NIGHT_BLOCK, reply_markup=hide_keyboard())
        return

    if barcode_value:
        existing = get_order_by_barcode(barcode_value)
        if existing:
            await message.answer(
                f"⚠️ Заказ с этим кодом уже зарегистрирован (заявка #{existing['id']}).",
                reply_markup=main_menu(),
            )
            await state.clear()
            return

    safe_fio = escape(fio or "—")
    safe_phone = escape(phone or "—")
    safe_username = escape(username)
    safe_delivery = escape(delivery) if delivery else "не указан"
    barcode_header = f"{barcode_label}: {escape(barcode_value)}\n\n" if barcode_value and barcode_label else ""
    caption = (
        f"{barcode_header}"
        f"📦 <b>Выдавать:</b>\n"
        f"ФИО: {safe_fio}\n"
        f"Тел: {safe_phone}\n"
        f"Адрес: {safe_delivery}\n"
        f"Username: {safe_username} (ID: {message.from_user.id})"
    )

    admin_ok = False
    try:
        await message.bot.send_document(
            ADMIN_ID,
            document=BufferedInputFile(payload, filename=filename),
            caption=caption,
            parse_mode="HTML",
        )
        admin_ok = True
    except Exception:
        logger.exception(
            "Forward order screenshot to admin failed user_id=%s", message.from_user.id
        )

    group_ok = False
    try:
        await message.bot.send_document(
            GROUP_ID,
            document=BufferedInputFile(payload, filename=filename),
            caption=caption,
            parse_mode="HTML",
        )
        group_ok = True
    except Exception:
        logger.exception(
            "Forward order screenshot to group failed user_id=%s", message.from_user.id
        )

    if not admin_ok and not group_ok:
        await message.answer(
            "❌ Не удалось отправить заявку администратору и в группу. "
            "Отправьте скриншот ещё раз или обратитесь в поддержку.",
            reply_markup=hide_keyboard(),
        )
        return

    order_id = create_order(
        user_id=message.from_user.id,
        username=username,
        fio=fio,
        phone=phone,
        barcode_value=barcode_value,
        delivery_address=delivery,
    )
    if barcode_value and barcode_label:
        add_barcode_scan(
            user_id=message.from_user.id,
            username=username,
            phone=phone or None,
            order_number=None,
            barcode_value=barcode_value,
        )
        await message.answer(
            f"Заявка #{order_id} успешно оформлена.\n{barcode_label} успешно распознан: {barcode_value}",
            reply_markup=main_menu(),
        )
    else:
        await message.answer(f"Заявка #{order_id} успешно оформлена.", reply_markup=main_menu())
    await state.clear()


@router.message(F.photo)
async def handle_photo_barcode(message: Message, state: FSMContext):
    profile = get_profile(message.from_user.id)
    fio_check = (profile.get("fio") or "").strip() if profile else ""
    phone_check = (profile.get("phone") or "").strip() if profile else ""
    address_check = (profile.get("delivery_address") or "").strip() if profile else ""
    if not fio_check or not phone_check or not address_check:
        await state.set_state(ProfileForm.fio)
        await message.answer(
            "Для оформления заказа сначала заполните профиль.\n\n"
            "Введите ФИО (Фамилия Имя Отчество):",
            reply_markup=hide_keyboard(),
        )
        return
    await _warn_if_after_18(message)
    await state.clear()
    photo = message.photo[-1]
    # Keep the handler responsive even during Telegram outages.
    photo_bytes = await message.bot.download(photo, timeout=20)
    if photo_bytes is None:
        await _send_with_menu(message, "❌ Не удалось загрузить фото.")
        return
    photo_bytes.seek(0)
    try:
        img = Image.open(photo_bytes).convert("RGB")
    except Exception:
        await _send_with_menu(message, "❌ Не удалось обработать изображение.")
        return
    decoded = _decode_robust(img)
    picked = _pick_best(decoded)
    if picked is None:
        await _send_with_menu(message, "❌ Код не найден на изображении.")
        return
    barcode_value, barcode_label = _get_code_text(*picked)
    if barcode_label == "QR" and _is_qr_blocked_time():
        await _send_with_menu(message, _QR_NIGHT_BLOCK)
        return
    existing = get_order_by_barcode(barcode_value)
    if existing:
        await _send_with_menu(
            message,
            f"⚠️ Заказ с этим кодом уже зарегистрирован (заявка #{existing['id']}).",
        )
        return
    profile = get_profile(message.from_user.id)
    fio = (profile.get("fio") or "").strip() if profile else ""
    phone = (profile.get("phone") or "").strip() if profile else ""
    delivery_raw = (profile.get("delivery_address") or "").strip() if profile else ""
    username = f"@{message.from_user.username}" if message.from_user.username else "нет"
    doc_filename = "barcode.png"
    try:
        img_cropped = _crop_to_barcode(img, decoded)
        out = io.BytesIO()
        img_cropped.convert("RGB").save(out, format="PNG")
        out.seek(0)
        payload = out.getvalue()
    except Exception:
        logger.exception("Failed to crop barcode image for user_id=%s", message.from_user.id)
        photo_bytes.seek(0)
        payload = photo_bytes.getvalue()
        doc_filename = "barcode.jpg"
    safe_barcode = escape(barcode_value)
    safe_fio = escape(fio or "—")
    safe_phone = escape(phone or "—")
    safe_username = escape(username)
    safe_delivery = escape(delivery_raw) if delivery_raw else "—"
    group_caption = (
        f"{barcode_label}: {safe_barcode}\n\n"
        f"📦 <b>Выдавать:</b>\n"
        f"ФИО: {safe_fio}\n"
        f"Тел: {safe_phone}\n"
        f"Адрес: {safe_delivery}\n"
        f"Username: {safe_username} (ID: {message.from_user.id})"
    )
    admin_ok = False
    try:
        await message.bot.send_document(
            ADMIN_ID,
            document=BufferedInputFile(payload, filename=doc_filename),
            caption=group_caption,
            parse_mode="HTML",
        )
        admin_ok = True
    except Exception:
        logger.exception(
            "Forward barcode photo to admin failed user_id=%s", message.from_user.id
        )

    group_ok = False
    try:
        await message.bot.send_document(
            GROUP_ID,
            document=BufferedInputFile(payload, filename=doc_filename),
            caption=group_caption,
            parse_mode="HTML",
        )
        group_ok = True
    except Exception:
        logger.exception(
            "Forward barcode photo to group failed user_id=%s", message.from_user.id
        )

    if not admin_ok and not group_ok:
        await _send_with_menu(
            message,
            "❌ Не удалось отправить штрихкод администратору и в группу. Попробуйте ещё раз.",
        )
        return
    order_id = create_order(
        user_id=message.from_user.id,
        username=username,
        fio=fio,
        phone=phone,
        barcode_value=barcode_value,
        delivery_address=delivery_raw,
    )
    add_barcode_scan(
        user_id=message.from_user.id,
        username=username,
        phone=phone or None,
        order_number=None,
        barcode_value=barcode_value,
    )
    await _send_with_menu(message, f"✅ Заявка #{order_id} оформлена. {barcode_label} распознан: {barcode_value}")


# --- Оформление заявки ---
@router.message(Command("order"))
async def cmd_order(message: Message, state: FSMContext):
    await _warn_if_after_18(message)
    await state.clear()
    await state.set_state(OrderForm.fio)
    await message.answer(
        "Оформление заявки.\n\nШаг 1 из 4: введите ФИО.",
        reply_markup=hide_keyboard(),
    )


@router.message(OrderForm.fio, F.text)
async def get_fio(message: Message, state: FSMContext):
    fio = (message.text or "").strip()
    if len(fio.split()) < 2:
        await message.answer("Введите ФИО полностью. Например: Иванов Иван Иванович")
        return
    await state.update_data(fio=fio)
    await state.set_state(OrderForm.phone)
    await message.answer("Шаг 2 из 4: введите номер телефона.")


@router.message(OrderForm.phone, F.text)
async def get_phone(message: Message, state: FSMContext):
    phone = (message.text or "").strip()
    allowed = set("+0123456789()- ")
    if not phone or any(ch not in allowed for ch in phone):
        await message.answer("Введите номер телефона. Например: +77777777777")
        return
    if sum(ch.isdigit() for ch in phone) < 10:
        await message.answer("Номер слишком короткий.")
        return
    await state.update_data(phone=phone)
    data = await state.get_data()
    upsert_profile(message.from_user.id, data["fio"], phone)
    await state.set_state(OrderForm.address)
    await _prompt_choose_delivery(message, "Шаг 3 из 4: выберите адрес доставки.")
