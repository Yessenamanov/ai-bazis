"""Conservative normalization: no fuzzy matching or factual inference."""
import re
import unicodedata
from decimal import Decimal, InvalidOperation


def clean(value: object) -> str:
    if value is None:
        return ""
    return " ".join(unicodedata.normalize("NFKC", str(value)).translate(
        str.maketrans({"−": "-", "–": "-", "—": "-", "‑": "-", "‐": "-", "\u200b": "", "\ufeff": ""})).split())


def key(value: object) -> str:
    return clean(value).casefold()


def number(value: object) -> Decimal:
    if isinstance(value, bool) or value is None:
        raise ValueError("Expected finite numeric value")
    raw = clean(value).replace(",", ".")
    if not re.fullmatch(r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)", raw):
        raise ValueError("Expected numeric value")
    try:
        result = Decimal(raw)
    except InvalidOperation as exc:
        raise ValueError("Expected numeric value") from exc
    if not result.is_finite():
        raise ValueError("Expected finite numeric value")
    return result


UNITS = {key(v): canonical for canonical, variants in {
    "шт.": ("шт.", "шт"), "м²": ("м²", "м2"), "лист": ("лист",),
    "упаковка": ("упаковка",), "рулон": ("рулон",), "комплект": ("комплект",)
}.items() for v in variants}
AVAILABILITY = {key(v): v for v in ("Уточнить", "Под заказ", "В наличии")}


def variants(value: object) -> tuple[str, ...]:
    return tuple(dict.fromkeys(clean(part) for part in clean(value).split("/") if clean(part)))


def phrase_in(phrase: str, text: str) -> bool:
    return re.search(r"(?<!\w)" + re.escape(key(phrase)) + r"(?!\w)", key(text)) is not None


def profile_value(value: object) -> str | None:
    raw = clean(value).upper().translate(str.maketrans({"С": "C", "Н": "H", "М": "M", "Р": "P"}))
    return raw if re.fullmatch(r"(?:C|H|HC|MP)\d+", raw) else None
