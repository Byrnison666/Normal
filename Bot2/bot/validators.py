import re


_CYRILLIC_PART = re.compile(r"^[а-яёА-ЯЁ][а-яёА-ЯЁ\-]*[а-яёА-ЯЁ]$")
_PHONE_DIGITS = re.compile(r"[\d]")
_PHONE_IN_TEXT = re.compile(
    r"(?:\+7|8)[\s\-()]*\d{3}[\s\-()]*\d{3}[\s\-()]*\d{2}[\s\-()]*\d{2}"
)
_ORDER_PATTERN = re.compile(r"^[0-9A-Za-zА-Яа-яёЁ\-]{4,30}$")


def validate_fio(text: str) -> str | None:
    """Validate and normalize full name (Фамилия Имя Отчество).

    Returns title-cased FIO or None if invalid.
    """
    parts = text.strip().split()
    if len(parts) != 3:
        return None
    for part in parts:
        if len(part) < 2 or not _CYRILLIC_PART.match(part):
            return None
    return " ".join(p.title() for p in parts)


def validate_phone(text: str) -> str | None:
    """Validate and normalize Russian phone number to +7XXXXXXXXXX.

    Returns normalized phone string or None if invalid.
    """
    digits = re.sub(r"\D", "", text)

    if len(digits) == 11 and digits[0] in ("7", "8"):
        digits = "7" + digits[1:]
    elif len(digits) == 10:
        digits = "7" + digits
    else:
        return None

    if len(digits) != 11 or not digits.startswith("7"):
        return None

    return f"+{digits}"


def validate_order_number(text: str) -> str | None:
    """Validate OZON order number.

    Returns stripped order number or None if invalid.
    """
    cleaned = text.strip()
    if not cleaned or not _ORDER_PATTERN.match(cleaned):
        return None
    return cleaned


def try_parse_all_fields(text: str) -> dict[str, str] | None:
    """Try to extract FIO, phone, and order number from a single message.

    Returns dict with keys 'name', 'phone', 'order_number' or None.
    """
    phone_match = _PHONE_IN_TEXT.search(text)
    if not phone_match:
        return None

    phone = validate_phone(phone_match.group())
    if not phone:
        return None

    remaining = text[: phone_match.start()] + text[phone_match.end() :]

    tokens = remaining.split()
    order_number = None
    order_idx = None

    for i, token in enumerate(tokens):
        cleaned = token.strip(".,;:!?")
        if re.match(r"^\d{6,}$", cleaned):
            order_number = validate_order_number(cleaned)
            if order_number:
                order_idx = i
                break

    if not order_number:
        return None

    name_tokens = [t for i, t in enumerate(tokens) if i != order_idx]
    name_text = " ".join(name_tokens)
    name = validate_fio(name_text)
    if not name:
        return None

    return {"name": name, "phone": phone, "order_number": order_number}
