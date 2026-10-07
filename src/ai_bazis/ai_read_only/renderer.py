"""Reviewed RU/KZ templates with authoritative data only; no model prose."""
import html
import re
import unicodedata

_LABELS = {
    "code": ("код", "код"), "category": ("категория", "санат"),
    "name": ("название", "атауы"), "subcategory": ("подкатегория", "ішкі санат"),
    "brand": ("бренд", "бренд"), "series": ("серия / модель", "серия / модель"),
    "material": ("материал", "материал"), "profile": ("профиль", "профиль"),
    "thickness": ("толщина, мм", "қалыңдығы, мм"), "length": ("длина, м", "ұзындығы, м"),
    "width": ("ширина, м", "ені, м"), "working_width": ("рабочая ширина, м", "жұмыс ені, м"),
    "full_width": ("полная ширина, м", "толық ені, м"), "area": ("площадь, м²/шт.", "ауданы, м²/дана"),
    "pack_qty": ("упаковка, шт.", "қаптама, дана"), "variants": ("цвета / варианты", "түстер / нұсқалар"),
    "color": ("цвет", "түс"), "coating": ("покрытие", "жабынды"),
}
_FAILURES = {
    "unsupported_fact": ("В каталоге нет подтверждённых данных для этого ответа.",
                         "Бұл жауап үшін каталогта расталған деректер жоқ."),
    "unsupported_intent": ("Эта операция не поддерживается в режиме чтения каталога.",
                           "Бұл әрекет каталогты оқу режимінде қолдау таппайды."),
    "source_unavailable": ("Не удалось получить источник каталога.", "Каталог көзіне қол жеткізу мүмкін болмады."),
    "partial_data": ("Источник каталога не прошёл проверку данных.", "Каталог көзі деректер тексеруінен өтпеді."),
    "timeout": ("Время обработки запроса истекло.", "Сұрауды өңдеу уақыты аяқталды."),
    "budget_exhausted": ("Достигнут лимит обработки запроса.", "Сұрауды өңдеу шегіне жетті."),
}


def _safe(value):
    """Neutralize markup, terminal escapes, control and directional sequences."""
    raw = re.sub(r"\x1b\[[0-?]*[ -/]*[@-~]", "", str(value))
    raw = " ".join("".join(c if unicodedata.category(c) not in {"Cc", "Cf"} else " " for c in raw).split())
    raw = html.escape(raw, quote=True)
    return re.sub(r"([\\`*_{}\[\]()#!|~])", r"\\\1", raw)


def _label(field, kk):
    return _LABELS.get(field, ("параметры товара", "тауар параметрлері"))[kk]


def render(outcome, language, *, data=None, fields=(), candidates=(), truncated=False,
           framing="neutral", reason=None, view="product") -> str:
    if outcome not in {"answered", "needs_clarification", "not_found", "cannot_answer"}:
        raise ValueError("Unknown answer outcome")
    if language not in {"ru", "kk"} or framing not in {"neutral", "greeting"}:
        raise ValueError("Invalid renderer language or framing")
    if view not in {"product", "price", "availability"}:
        raise ValueError("Invalid factual view")
    kk = language == "kk"
    lines = ["Сәлеметсіз бе!" if kk else "Здравствуйте!"] if framing == "greeting" else []
    if outcome == "cannot_answer":
        lines.append(_FAILURES.get(reason, ("Не удалось безопасно подтвердить ответ по каталогу.",
                                            "Каталог бойынша жауапты қауіпсіз растау мүмкін болмады."))[kk])
    elif outcome == "not_found":
        lines.append("Осы сұрау бойынша сатылатын позиция табылмады." if kk else
                     "Продаваемая позиция по этому запросу не найдена.")
    elif outcome == "needs_clarification":
        field_names = [f.get("field") if isinstance(f, dict) else f for f in fields]
        labels = ", ".join(dict.fromkeys(_label(f, kk) for f in field_names))
        lines.append(("Нақтылаңыз: " if kk else "Уточните: ") + (labels or ("тауар коды немесе параметрлері" if kk else "код или параметры товара")) + ".")
        for field in fields:
            if isinstance(field, dict) and field.get("candidates"):
                lines.append(_label(field.get("field"), kk) + ": " + "; ".join(_safe(v) for v in field["candidates"]) + ".")
        if candidates:
            lines.append("Каталогтағы нұсқалар (тауар таңдалған жоқ):" if kk else
                         "Варианты в каталоге (товар не выбран):")
            for candidate in candidates:
                identity = [candidate.get("code"), candidate.get("name")]
                identity.extend(candidate.get(f) for f in ("brand", "series", "profile", "thickness"))
                lines.append("; ".join(_safe(v) for v in identity if v is not None))
        if truncated:
            lines.append("Барлық нұсқа көрсетілмеген; іздеу параметрлерін нақтылаңыз." if kk else
                         "Показаны не все варианты; уточните параметры поиска.")
    else:
        if not isinstance(data, dict):
            raise ValueError("Authoritative product data required")
        product = data.get("product", data)
        if not isinstance(product, dict) or not product.get("code"):
            raise ValueError("Authoritative identity required")
        identity = [_safe(product["code"])]
        if product.get("name"):
            identity.append(_safe(product["name"]))
        lines.append(" — ".join(identity))
        if view in {"product", "price"}:
            price, unit = product.get("price"), product.get("unit")
            if price is not None and unit:
                lines.append(("Бағасы: " if kk else "Цена: ") + _safe(price) + " ₸/" + _safe(unit) + ".")
            else:
                lines.append("Бағасы туралы расталған деректер жоқ." if kk else "Нет подтверждённых данных о цене.")
        if view in {"product", "price", "availability"}:
            availability = product.get("availability")
            statuses = {"Уточнить": ("Уточнить — наличие нужно уточнить", "Уточнить — қолда бар-жоғын нақтылау керек"),
                        "Под заказ": ("Под заказ", "Под заказ — тапсырыс бойынша"),
                        "В наличии": ("В наличии (записанный статус; склад сейчас не проверен)",
                                      "В наличии (жазылған мәртебе; қойма қазір тексерілген жоқ)")}
            status = statuses.get(availability, ("нет подтверждённых данных", "расталған деректер жоқ"))[kk]
            lines.append(("Каталогтағы мәртебе: " if kk else "Статус в каталоге: ") + status + ".")
            if product.get("lead_time"):
                lines.append(("Каталогтағы жеткізу мерзімі: " if kk else "Срок поставки в каталоге: ") + _safe(product["lead_time"]) + ".")
        if view == "product":
            for field in ("category", "subcategory", "brand", "series", "material", "profile", "thickness", "length",
                          "width", "working_width", "full_width", "area", "pack_qty", "variants", "coating"):
                value = product.get(field)
                if value is None or value == [] or value == () or value == "":
                    continue
                text = "; ".join(_safe(v) for v in value) if isinstance(value, (list, tuple)) else _safe(value)
                lines.append(_label(field, kk) + ": " + text + ".")
            if product.get("note"):
                lines.append(("Каталог ескертпесі (дәйексөз): «" if kk else "Примечание каталога (цитата): «") + _safe(product["note"]) + "».")
        for warning in product.get("warnings", ()):
            lines.append(("Каталог ескертуі: «" if kk else "Предупреждение каталога: «") + _safe(warning) + "».")
        if product.get("record_type") == "calculated_bundle":
            lines.append("Ескерту: компоненттердің есептік сомасы; жеткізушінің жеке артикулы емес." if kk else
                         "Предупреждение: расчётная сумма компонентов; не отдельный артикул поставщика.")
        provenance = product.get("provenance", product)
        as_of = provenance.get("as_of")
        if not as_of or as_of == "unknown":
            lines.append("Жүктелген каталог бойынша; өзектілік күні көрсетілмеген." if kk else
                         "По загруженному каталогу; дата актуальности не указана.")
        else:
            lines.append(("Жүктелген каталог бойынша; деректер күні: " if kk else
                          "По загруженному каталогу; дата данных: ") + _safe(as_of) + ".")
        if provenance.get("source_version"):
            lines.append(("Каталог нұсқасы: " if kk else "Версия каталога: ") + _safe(provenance["source_version"]) + ".")
    return "\n".join(lines)
