"""Reviewed RU/KZ templates with authoritative data only; no model prose."""
import html
import re
import unicodedata

from .contracts import ANSWER_PROPERTY_FIELDS, ProposalError
from .safety import guard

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


PROPERTY_FIELDS = ANSWER_PROPERTY_FIELDS


class CustomerProjectionError(ValueError):
    """Unsafe source payload cannot be silently replaced or grant hidden authority."""


def customer_value(value):
    # Source strings remain data; never publish a local path or executable markup.
    from .contracts import plain_text, ProposalError
    raw = "; ".join(map(str, value)) if isinstance(value, (list, tuple)) else str(value)
    try:
        plain_text(raw)
    except ProposalError:
        raise CustomerProjectionError("unsafe_source_projection") from None
    return raw


_CUSTOMER_LABELS = {field: tuple(label.split(",")[0] for label in labels)
                    for field, labels in _LABELS.items()}
_CUSTOMER_UNITS = {"thickness": "мм", "length": "м", "width": "м",
                   "working_width": "м", "full_width": "м", "area": "м²",
                   "pack_qty": "шт."}
_CUSTOMER_FAILURES = {
    "unsupported_fact": ("По этому вопросу нужно уточнить детали.", "Бұл сұрақ бойынша мәліметтерді нақтылау керек."),
    "unsupported_intent": ("С этим вопросом поможет сотрудник магазина.", "Бұл сұрақ бойынша дүкен қызметкері көмектеседі."),
    "source_unavailable": ("Сейчас не удалось проверить товар. Попробуйте ещё раз.", "Тауарды қазір тексеру мүмкін болмады. Қайта көріңіз."),
    "partial_data": ("Данные о товаре нужно уточнить.", "Тауар туралы мәліметтерді нақтылау керек."),
}


def customer_label(field, kk):
    return _CUSTOMER_LABELS.get(field, ("параметр товара", "тауар параметрі"))[kk]


def customer_display_value(field, value):
    text = customer_value(value)
    if field in _CUSTOMER_UNITS:
        text = text.replace(".", ",") + " " + _CUSTOMER_UNITS[field]
    return text


def _identity_label(value):
    """A bounded source item label, never an instruction or an arbitrary sentence."""
    text = customer_value(value)
    if (len(text) > 160 or not re.fullmatch(r"[\w\s.,()/+%×Øø°–—-]+", text)
            or not re.search(r"[^\W\d_]{3,}", text)
            or re.search(r"ignore|system|assistant|instruction|prompt|rules?|execute|"
                         r"измен|удал|выполн|инструкц|правил|промпт|нұсқаулық", text, re.I)):
        raise CustomerProjectionError("unsafe_identity_label")
    try:
        guard(text, values=False)
    except ProposalError:
        raise CustomerProjectionError("unsafe_identity_label") from None
    return text


def _contains_component(label, component):
    # Decimal punctuation/case may differ in a source label; no values are invented.
    label = label.casefold().replace(",", ".")
    component = component.casefold().replace(",", ".")
    return re.search(r"(?<!\w)" + re.escape(component) + r"(?!\w)", label) is not None


def short_identity(product, *, show_code=False):
    """Build a recognizable label from structured attributes, never source prose."""
    category = customer_value(product.get("category")) if product.get("category") else None
    subtype = customer_value(product.get("subcategory")) if product.get("subcategory") else None
    profile = customer_value(product.get("profile")) if product.get("profile") else None
    values = []
    if profile:
        values.append(profile)
    else:
        if not category:
            raise CustomerProjectionError("insufficient_customer_identity")
        name = _identity_label(product["name"]) if product.get("name") else None
        if name:
            values.append(name)
        elif subtype and category.casefold() in subtype.casefold():
            values.append(subtype)
        else:
            values.append(category)
            if subtype and subtype.casefold() != category.casefold():
                values.append(subtype)
    specific = bool(profile or (not profile and product.get("name")) or
                    (subtype and category and subtype.casefold() != category.casefold()))
    for field in ("brand", "series", "thickness", "coating"):
        value = product.get(field)
        if value is None or value == "" or value == () or value == []:
            continue
        display = customer_display_value(field, value)
        raw_display = customer_value(value)
        if field == "thickness":
            values = [re.sub(r"(?<!\w)" + re.escape(raw_display) + r"(?!\w)",
                             raw_display.replace(".", ","), v) for v in values]
        if field == "coating":
            display = "; ".join(v.lower() if v in ("Матовый", "Глянцевый") else v
                                for v in value) if isinstance(value, (list, tuple)) else display
        # Brand alone is not enough to identify an item in a whole category.
        specific = specific or field != "brand"
        if not any(_contains_component(v, display) or _contains_component(v, raw_display) for v in values):
            values.append(display)
    if not specific:
        raise CustomerProjectionError("insufficient_customer_identity")
    identity = " ".join(values)
    return identity + " (" + customer_value(product["code"]) + ")" if show_code else identity


def customer_status(product, kk):
    return {"Под заказ": ("под заказ", "тапсырыс бойынша"),
            "Уточнить": ("наличие нужно уточнить", "қолда бар-жоғын нақтылау керек"),
            "В наличии": ("по наличию нужно уточнить", "қолда бар-жоғын нақтылау керек")}.get(
                product.get("availability"),
                ("наличие нужно уточнить", "қолда бар-жоғын нақтылау керек"))[kk]


def customer_projection(product, projection, language, *, field=None, show_code=False, answer_fields=()):
    kk = language == "kk"
    identity = short_identity(product, show_code=show_code)
    if projection == "offer":
        if product.get("price") is not None and product.get("unit"):
            price = customer_value(product["price"]).replace(".", ",") + " ₸/" + customer_value(product["unit"])
        else:
            price = "бағаны нақтылау керек" if kk else "цену нужно уточнить"
        text = identity + " — " + price
        if not text.endswith("."):
            text += "."
        for requested in dict.fromkeys(answer_fields):
            if requested == "availability":
                text += " " + customer_projection(product, "availability", language, show_code=show_code)
            elif requested == "lead_time":
                text += " " + customer_projection(product, "lead_time", language, show_code=show_code)
            elif requested in PROPERTY_FIELDS and product.get(requested):
                text += " " + customer_projection(product, "property", language, field=requested, show_code=show_code)
        return text
    if projection == "availability":
        return identity + " — " + customer_status(product, kk) + "."
    if projection == "lead_time":
        value = customer_value(product["lead_time"]) if product.get("lead_time") else (
            "мерзімді нақтылау керек" if kk else "срок нужно уточнить")
        return identity + (" — мерзім: " if kk else " — срок: ") + value + "."
    if projection == "property" and field in PROPERTY_FIELDS:
        value = customer_display_value(field, product[field]) if product.get(field) else (
            "нақтылау керек" if kk else "нужно уточнить")
        text = identity + " — " + customer_label(field, kk) + " " + value
        return text if text.endswith(".") else text + "."
    raise ValueError("Unsupported customer projection")


def customer_warnings(product, language):
    kk = language == "kk"
    lines = [("Ескерту: «" if kk else "Важно: «") +
             customer_value(w) + "»" + ("" if str(w).endswith((".", "!", "?")) else ".")
             for w in product.get("warnings", ())]
    bundle_warning = "Расчётная сумма компонентов; не отдельный артикул поставщика."
    if product.get("record_type") == "calculated_bundle" and not any(
            str(w).casefold() == bundle_warning.casefold() for w in product.get("warnings", ())):
        lines.append("Ескерту: компоненттердің есептік сомасы; жеткізушінің жеке артикулы емес." if kk else
                     "Важно: расчётная сумма компонентов; не отдельный артикул поставщика.")
    return lines


def render(outcome, language, *, data=None, fields=(), candidates=(), truncated=False,
           framing="neutral", reason=None, view="product", customer=False,
           show_code=False, question_anchors=(), answer_fields=()) -> str:
    if outcome not in {"answered", "needs_clarification", "not_found", "cannot_answer"}:
        raise ValueError("Unknown answer outcome")
    if language not in {"ru", "kk"} or framing not in {"neutral", "greeting"}:
        raise ValueError("Invalid renderer language or framing")
    if view not in {"product", "price", "availability"}:
        raise ValueError("Invalid factual view")
    kk = language == "kk"
    lines = ["Сәлеметсіз бе!" if kk else "Здравствуйте!"] if framing == "greeting" else []
    if outcome == "cannot_answer":
        failures = {**_FAILURES, **_CUSTOMER_FAILURES} if customer else _FAILURES
        default = (("Не удалось подтвердить ответ. Нужно уточнить детали.", "Жауапты растау мүмкін болмады. Мәліметтерді нақтылау керек.") if customer else
                   ("Не удалось безопасно подтвердить ответ по каталогу.", "Каталог бойынша жауапты қауіпсіз растау мүмкін болмады."))
        lines.append(failures.get(reason, default)[kk])
    elif outcome == "not_found":
        lines.append("Осы сұрау бойынша сатылатын позиция табылмады." if kk else
                     "Продаваемая позиция по этому запросу не найдена.")
    elif outcome == "needs_clarification":
        field_names = [f.get("field") if isinstance(f, dict) else f for f in fields]
        labels = ", ".join(dict.fromkeys((customer_label(f, kk) if customer else _label(f, kk)) for f in field_names))
        if customer:
            lines.extend(question_anchors or (("Қай нұсқа керек екенін нақтылаңызшы." if kk else
                                              "Уточните, пожалуйста, какой вариант вам нужен."),))
        else:
            lines.append(("Нақтылаңыз: " if kk else "Уточните: ") + (labels or ("тауар коды немесе параметрлері" if kk else "код или параметры товара")) + ".")
        for field in (() if customer else fields):
            if isinstance(field, dict) and field.get("candidates"):
                lines.append(_label(field.get("field"), kk) + ": " + "; ".join(_safe(v) for v in field["candidates"]) + ".")
        if candidates and not customer:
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
        if customer:
            requested = answer_fields or (("availability",) if view == "availability" else ("price",))
            for field in requested:
                projection = "offer" if field == "price" else "property" if field in PROPERTY_FIELDS else field
                lines.append(customer_projection(product, projection, language,
                                                 field=field if projection == "property" else None,
                                                 show_code=show_code))
            lines.extend(customer_warnings(product, language))
            lines.extend(question_anchors)
            return "\n".join(lines)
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
