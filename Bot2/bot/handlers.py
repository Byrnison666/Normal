import io
import logging
from html import escape

from aiogram import F, Router
from aiogram.filters import Command, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import BufferedInputFile, CallbackQuery, Message
from PIL import Image, ImageEnhance, ImageFilter, ImageOps
from pyzbar import pyzbar

from bot.config import ADMIN_ID, GROUP_ID
from bot.database import (
    add_barcode_scan,
    get_profile,
    set_delivery_address,
    upsert_profile,
)
from bot.keyboard import delivery_address_keyboard, hide_keyboard, main_menu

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


def _pick_code(decoded):
    """
    Выбирает "лучший" код из списка pyzbar.decode().
    Правило: если есть QR — берём QR (Wildberries), иначе берём первый (обычно линейный штрихкод).
    """
    if not decoded:
        return None
    for item in decoded:
        if (getattr(item, "type", "") or "").upper() == "QRCODE":
            return item
    return decoded[0]


def _iter_barcode_variants(img: Image.Image):
    """
    Те же преобразования, что и при распознавании.
    coord_scale = (ширина variant) / (ширина img) — чтобы перевести rect pyzbar в координаты исходника.
    """
    w, h = img.size
    gray = ImageOps.grayscale(img)
    yield img, 1.0
    yield gray, 1.0
    auto = ImageOps.autocontrast(gray)
    yield auto, 1.0
    yield auto.filter(ImageFilter.SHARPEN), 1.0
    yield ImageEnhance.Contrast(gray).enhance(3.0), 1.0
    for thresh in (80, 100, 128, 160, 200):
        yield auto.point(lambda x, t=thresh: 255 if x > t else 0), 1.0
    blurred = gray.filter(ImageFilter.GaussianBlur(radius=1))
    yield blurred, 1.0
    blurred_contrast = ImageEnhance.Contrast(blurred).enhance(2.5)
    yield blurred_contrast, 1.0
    for thresh in (100, 128, 160):
        yield blurred_contrast.point(lambda x, t=thresh: 255 if x > t else 0), 1.0
    if max(w, h) < 2000:
        scaled = gray.resize((w * 2, h * 2), Image.LANCZOS)
        yield scaled, 2.0
        scaled_auto = ImageOps.autocontrast(scaled)
        for thresh in (100, 128, 160):
            yield scaled_auto.point(lambda x, t=thresh: 255 if x > t else 0), 2.0
    if max(w, h) > 1000:
        small = gray.resize((w // 2, h // 2), Image.LANCZOS)
        yield small, 0.5


def _decode_robust(img: Image.Image) -> list:
    """Пробует несколько стратегий обработки для распознавания штрихкодов со скриншотов."""
    for variant, _scale in _iter_barcode_variants(img):
        decoded = pyzbar.decode(variant)
        if decoded:
            return decoded
    return []


def _crop_to_barcode(img: Image.Image) -> Image.Image:
    """Обрезает вокруг найденного кода. Поля симметричные (~12% стороны кода), чтобы не срезать quiet zone."""
    for variant, coord_scale in _iter_barcode_variants(img):
        decoded = pyzbar.decode(variant)
        picked = _pick_code(decoded)
        if picked is None:
            continue
        r = picked.rect
        left = int(round(r.left / coord_scale))
        top = int(round(r.top / coord_scale))
        bw = max(1, int(round(r.width / coord_scale)))
        bh = max(1, int(round(r.height / coord_scale)))
        mx = max(12, (bw + 7) // 8)
        my = max(mx, (bh + 7) // 8)
        x1 = max(0, left - mx)
        y1 = max(0, top - my)
        x2 = min(img.width, left + bw + mx)
        y2 = min(img.height, top + bh + my)
        if x2 <= x1 or y2 <= y1:
            continue
        return img.crop((x1, y1, x2, y2))
    return img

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
    if fio and phone:
        await message.answer(START_TEXT, reply_markup=main_menu())
        return
    await state.set_state(ProfileForm.fio)
    await message.answer(
        "Приветствую 👋\n\nДля оформления заказов укажите ФИО (Фамилия Имя Отчество):",
        reply_markup=hide_keyboard(),
    )


# --- Зарегистрировать заказ ---
@router.message(F.text == "Зарегистрировать заказ")
async def btn_register_order(message: Message, state: FSMContext):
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
    await state.clear()
    await message.answer(
        "Профиль сохранён. Теперь вы можете оформлять заявки — достаточно отправить скриншот штрихкода.",
        reply_markup=main_menu(),
    )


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
    photo_bytes = await message.bot.download(photo)
    barcode_value = None
    barcode_label = None

    if not photo_bytes:
        await message.answer(
            "❌ Не удалось загрузить фото. Отправьте скриншот ещё раз.",
            reply_markup=hide_keyboard(),
        )
        return

    photo_bytes.seek(0)
    try:
        img = Image.open(photo_bytes).convert("RGB")
        decoded = _decode_robust(img)
        picked = _pick_code(decoded)
        if picked is not None:
            barcode_value = picked.data.decode("utf-8", errors="replace")
            barcode_type = (getattr(picked, "type", "") or "").upper()
            barcode_label = "QR" if barcode_type == "QRCODE" else "Штрихкод"
        img = _crop_to_barcode(img)
        out = io.BytesIO()
        img.save(out, format="JPEG", quality=90)
        out.seek(0)
        payload = out.getvalue()
    except Exception:
        photo_bytes.seek(0)
        payload = photo_bytes.getvalue()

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
        await message.bot.send_photo(
            ADMIN_ID,
            photo=BufferedInputFile(payload, filename="screenshot.jpg"),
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
        await message.bot.send_photo(
            GROUP_ID,
            photo=BufferedInputFile(payload, filename="screenshot.jpg"),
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

    if barcode_value and barcode_label:
        add_barcode_scan(
            user_id=message.from_user.id,
            username=username,
            phone=phone or None,
            order_number=None,
            barcode_value=barcode_value,
        )
        await message.answer(
            f"Заявка успешно оформлена.\n{barcode_label} успешно распознан: {barcode_value}",
            reply_markup=main_menu(),
        )
    else:
        await message.answer("Заявка успешно оформлена.", reply_markup=main_menu())
    await state.clear()


@router.message(F.photo)
async def handle_photo_barcode(message: Message, state: FSMContext):
    await state.clear()
    photo = message.photo[-1]
    photo_bytes = await message.bot.download(photo)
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
    if not decoded:
        await _send_with_menu(message, "❌ Код не найден на изображении.")
        return
    picked = _pick_code(decoded)
    if picked is None:
        await _send_with_menu(message, "❌ Код не найден на изображении.")
        return
    barcode_value = picked.data.decode("utf-8", errors="replace")
    barcode_type = (getattr(picked, "type", "") or "").upper()
    barcode_label = "QR" if barcode_type == "QRCODE" else "Штрихкод"
    profile = get_profile(message.from_user.id)
    fio = (profile.get("fio") or "").strip() if profile else ""
    phone = (profile.get("phone") or "").strip() if profile else ""
    delivery_raw = (profile.get("delivery_address") or "").strip() if profile else ""
    username = f"@{message.from_user.username}" if message.from_user.username else "нет"
    try:
        img_cropped = _crop_to_barcode(img)
        out = io.BytesIO()
        img_cropped.convert("RGB").save(out, format="JPEG", quality=90)
        out.seek(0)
        payload = out.getvalue()
    except Exception:
        logger.exception("Failed to crop barcode image for user_id=%s", message.from_user.id)
        photo_bytes.seek(0)
        payload = photo_bytes.getvalue()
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
        await message.bot.send_photo(
            ADMIN_ID,
            photo=BufferedInputFile(payload, filename="barcode.jpg"),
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
        await message.bot.send_photo(
            GROUP_ID,
            photo=BufferedInputFile(payload, filename="barcode.jpg"),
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
    add_barcode_scan(
        user_id=message.from_user.id,
        username=username,
        phone=phone or None,
        order_number=None,
        barcode_value=barcode_value,
    )
    await _send_with_menu(message, f"✅ {barcode_label} успешно распознан: {barcode_value}")


# --- Оформление заявки ---
@router.message(Command("order"))
async def cmd_order(message: Message, state: FSMContext):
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
