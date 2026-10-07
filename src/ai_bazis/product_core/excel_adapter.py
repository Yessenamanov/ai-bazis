"""Single-sheet, read-only adapter. Invalid imports never expose a partial catalog."""
from datetime import date, datetime, timezone
from hashlib import sha256
from io import BytesIO
from pathlib import Path
import re
from zipfile import BadZipFile

from openpyxl import load_workbook
from openpyxl.utils.exceptions import InvalidFileException
from xml.etree.ElementTree import ParseError

from .errors import CoreError, ImportIssue
from .models import Product, Provenance
from .normalize import AVAILABILITY, UNITS, clean, key, number, profile_value, variants

HEADERS = {
    "category": ("Класс", "Категория"), "code": ("Код",), "name": ("Товар",),
    "subcategory": ("Подкатегория",), "brand": ("Бренд",), "series": ("Серия / модель",),
    "material": ("Материал",), "thickness": ("Толщина, мм",), "length": ("Длина, м",),
    "width": ("Ширина, м",), "working_width": ("Рабочая ширина, м", "Монтажная ширина, м"),
    "full_width": ("Полная ширина, м",), "area": ("Площадь, м²/шт",),
    "variants": ("Цвета / варианты",), "coating": ("Вид / покрытие",),
    "price": ("Цена, тг",), "unit": ("За",), "availability": ("Наличие",),
    "lead_time": ("Срок поставки",), "pack_qty": ("Упаковка, шт.",),
    "note": ("Примечание",), "as_of": ("Дата актуальности",),
}
ALIASES = {key(label): field for field, labels in HEADERS.items() for label in labels}
# Schema presence is required even when individual factual cells may be empty.
# v1 has no dedicated width/freshness columns; labelled notes may supply widths.
OPTIONAL = frozenset(("working_width", "full_width", "as_of"))
REQUIRED = frozenset(HEADERS) - OPTIONAL
HEADER_ANCHORS = frozenset(("category", "code", "name", "price", "unit", "availability"))
GEOMETRY = ("thickness", "length", "width", "working_width", "full_width", "area", "pack_qty")


def _mapping(cells, row_number):
    fields = [ALIASES.get(key(cell.value)) for cell in cells]
    present = {field for field in fields if field}
    # A broken/repeated header must not be interpreted with the previous mapping.
    if len(present & HEADER_ANCHORS) >= 3:
        missing = REQUIRED - present
        duplicates = {field for field in present if fields.count(field) > 1}
        if missing or duplicates:
            raise CoreError("partial_data", "Invalid worksheet header", issues=(
                ImportIssue(row_number, "headers", f"Missing: {sorted(missing)}; duplicates: {sorted(duplicates)}"),))
        return {field: i for i, field in enumerate(fields) if field}
    return None


def _note_width_values(note):
    """Yield only explicitly labelled metre widths, including repeated evidence.

    Bare `полная` is accepted only inside an adjacent labelled working/full pair.
    Separate standalone dimensions require their own `ширина` label.
    """
    numeric = r"([+\-\d.,]+)"
    metre = r"\s*м(?!\w)"
    separator = r"\s*[:=]?\s*"
    text = key(note)
    paired = r"(?<!\w)рабочая\s*/\s*полная\s+ширина" + separator + numeric + r"\s*/\s*" + numeric + metre
    adjacent = (r"(?<!\w)рабочая\s+ширина" + separator + numeric + metre
                + r"\s*[,;]\s*полная(?:\s+ширина)?" + separator + numeric + metre)
    for pattern in (paired, adjacent):
        for match in re.finditer(pattern, text):
            yield from zip(("working_width", "full_width"), match.groups())
    for field, label in (("working_width", "рабочая"), ("full_width", "полная")):
        for match in re.finditer(r"(?<!\w)" + label + r"\s+ширина" + separator + numeric + metre, text):
            yield field, match.group(1)


def _record(cells, mapping, provenance):
    values = {field: cells[i].value if i < len(cells) else None for field, i in mapping.items()}
    issues = []

    def fail(field, reason):
        issues.append(ImportIssue(provenance.source_row, field, reason))

    for field, i in mapping.items():
        if i < len(cells) and cells[i].data_type == "f":
            fail(field, "Formula in factual field")
    code = clean(values.get("code")).upper()
    if not code or not re.fullmatch(r"[\w]+(?:-[\w]+)*", code, re.UNICODE):
        fail("code", "Missing or malformed code")
    for field in ("name", "category"):
        if not clean(values.get(field)):
            fail(field, "Required value is missing")
    note = clean(values.get("note"))
    unit = UNITS.get(key(values.get("unit")))
    availability = AVAILABILITY.get(key(values.get("availability")))
    if unit is None:
        fail("unit", "Unknown or missing unit")
    if availability is None:
        fail("availability", "Unknown or missing availability")
    record_type = "product"
    if key(values.get("subcategory")) == "справочная строка" or "справочная строка" in key(note):
        record_type = "reference"
    elif unit == "комплект" and "расчётная сумма" in key(note) and "не отдельный артикул" in key(note):
        record_type = "calculated_bundle"
    price = None
    if values.get("price") is not None:
        try:
            price = number(values["price"])
        except ValueError:
            fail("price", "Price must be numeric")
    if record_type != "reference" and (price is None or price <= 0):
        fail("price", "Sellable price must be greater than zero")
    geometry = {}
    for field in GEOMETRY:
        raw = values.get(field)
        geometry[field] = None
        if raw is None or clean(raw) == "":
            continue
        if field == "thickness" and record_type == "reference":
            try:
                geometry[field] = number(raw)
            except ValueError:
                geometry[field] = clean(raw)
            continue
        try:
            geometry[field] = number(raw)
            if geometry[field] <= 0:
                raise ValueError()
            if field == "pack_qty" and geometry[field] != geometry[field].to_integral_value():
                raise ValueError()
        except ValueError:
            fail(field, "Expected positive numeric value (integer for pack_qty)")
    # Compare every labelled note occurrence with columns and previous evidence.
    for field, raw in _note_width_values(note):
        try:
            explicit = number(raw)
            if explicit <= 0:
                raise ValueError()
        except ValueError:
            fail(field, "Invalid explicit dimension in note")
            continue
        if geometry[field] is not None and geometry[field] != explicit:
            fail(field, "Conflicting explicit width evidence")
        geometry[field] = explicit
    as_of = "unknown"
    if clean(values.get("as_of")):
        raw = values["as_of"]
        try:
            as_of = raw.isoformat() if isinstance(raw, (date, datetime)) else date.fromisoformat(clean(raw)).isoformat()
        except ValueError:
            fail("as_of", "Explicit freshness date is invalid")
    if issues:
        return None, tuple(issues)
    provenance = Provenance(provenance.source_file, provenance.source_version, provenance.source_sheet,
                            provenance.source_row, provenance.imported_at, as_of)
    def text(field):
        return clean(values.get(field)) or None
    series = text("series")
    profile = profile_value(series)
    if profile is None:
        explicit_profiles = {profile_value(token) for token in clean(values.get("name")).split()}
        explicit_profiles.discard(None)
        if len(explicit_profiles) == 1:
            profile = explicit_profiles.pop()
    warnings = ("Расчётная сумма компонентов; не отдельный артикул поставщика.",) if record_type == "calculated_bundle" else ()
    return Product(code, clean(values["category"]), clean(values["name"]), text("subcategory"),
                   text("brand"), series, text("material"), **geometry,
                   variants=variants(values.get("variants")), coating=variants(values.get("coating")),
                   price=price, unit=unit, availability=availability, lead_time=text("lead_time"),
                   note=text("note"), profile=profile, record_type=record_type,
                   provenance=provenance, warnings=warnings), ()


def import_catalog(path: str | Path):
    """Return Catalog or raise CoreError; any invalid product prevents publication."""
    from .search import Catalog
    source = Path(path)
    if source.suffix.lower() != ".xlsx":
        raise CoreError("source_unavailable", "Expected .xlsx source", source_file=str(source))
    try:
        content = source.read_bytes()
    except OSError as exc:
        raise CoreError("source_unavailable", "Cannot read source", source_file=str(source)) from exc
    version = f"{source.name}:{sha256(content).hexdigest()}"
    imported_at = datetime.now(timezone.utc).isoformat()
    workbook = None
    try:
        workbook = load_workbook(BytesIO(content), read_only=True, data_only=False, keep_links=False)
        if "Все товары" not in workbook.sheetnames:
            raise CoreError("source_unavailable", "Worksheet Все товары is missing")
        sheet = workbook["Все товары"]
        # Ignore absent/wrong declared dimensions; consume actual XML rows.
        sheet.reset_dimensions()
        mapping = None
        products, issues, seen = [], [], {}
        for row_number, cells in enumerate(sheet.iter_rows(), start=1):
            if not any(clean(cell.value) for cell in cells):
                continue
            new_mapping = _mapping(cells, row_number)
            if new_mapping is not None:
                mapping = new_mapping
                continue
            if mapping is None:
                # Preamble consists only of a title/description. No data may be lost before a header.
                if sum(bool(clean(cell.value)) for cell in cells) > 1:
                    issues.append(ImportIssue(row_number, "headers", "Data before a valid header"))
                continue
            bearing = tuple(field for field in mapping if field != "category")
            if not any(field in mapping and mapping[field] < len(cells) and clean(cells[mapping[field]].value)
                       for field in bearing):
                # Current structural titles occupy only category; other unknown content is not ignored.
                if sum(bool(clean(cell.value)) for cell in cells) > 1:
                    issues.append(ImportIssue(row_number, "row", "Unrecognized non-structural row"))
                continue
            provenance = Provenance(str(source.resolve()), version, "Все товары", row_number, imported_at)
            product, defects = _record(cells, mapping, provenance)
            issues.extend(defects)
            code = key(cells[mapping["code"]].value) if mapping["code"] < len(cells) else ""
            if code:
                if code in seen:
                    issues.append(ImportIssue(row_number, "code", "Duplicate code", seen[code]))
                else:
                    seen[code] = row_number
            if product:
                products.append(product)
        if mapping is None or not products:
            issues.append(ImportIssue(None, "worksheet", "No valid products/header"))
        if issues:
            raise CoreError("partial_data", "Catalog validation failed", issues=tuple(issues))
        return Catalog(tuple(products))
    except CoreError as exc:
        exc.source_file = str(source.resolve())
        raise
    except (BadZipFile, InvalidFileException, ParseError, KeyError, ValueError, OSError, EOFError) as exc:
        raise CoreError("source_unavailable", "Invalid or unreadable workbook", source_file=str(source.resolve())) from exc
    except Exception as exc:
        raise CoreError("tool_error", "Unexpected import failure", source_file=str(source.resolve())) from exc
    finally:
        if workbook is not None:
            workbook.close()
