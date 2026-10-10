from collections import Counter
from datetime import date
from decimal import Decimal
from hashlib import sha256
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile
import json
import re

import pytest
from openpyxl import load_workbook

from ai_bazis.product_core import CoreError, import_catalog
from conftest import BASE, HEADERS, SOURCE


EXPECTED_SHA256 = "062d0e5890db2e0ad349689a4c5c1baf7265bfa599c8564211556dd97ee47270"
REQUIRED_V1_SCHEMA = tuple(HEADERS)


@pytest.mark.parametrize("source,canonical,cyrillic", [
    ("C20", "C20", "С20"), ("С20", "C20", "С20"),
    ("HC35", "HC35", "НС35"), ("НС35", "HC35", "НС35"),
    ("MP20", "MP20", "МР20"), ("МР20", "MP20", "МР20")])
def test_profile_alphabet_equivalence_is_scoped(workbook, source, canonical, cyrillic):
    catalog = import_catalog(workbook([{**BASE, "Серия / модель": source,
        "Товар": "Профнастил " + source, "Бренд": "СBrand", "Код": "СKU-1"}]))
    original = catalog.records[0].to_dict()
    for spelling in (canonical, cyrillic, canonical.lower(), cyrillic.lower()):
        structured = catalog.search(profile=spelling)
        assert structured.status == "found"
        assert catalog.search("Профлист " + spelling) == structured
        assert catalog.search(spelling, profile=source) == structured
    assert catalog.records[0].to_dict() == original
    assert original["series"] == source and original["name"] == "Профнастил " + source
    alternate = cyrillic if source == canonical else canonical
    for filters in ({"brand": "CBrand"}, {"code": "CKU-1"},
                    {"name": "Профнастил " + alternate},
                    {"series": alternate}, {"profile": "C21"}):
        assert catalog.search(**filters).status == "not_found"
    for text in ("Профлист C20 extra", "Профлист X20", "Профлист C21"):
        assert catalog.search(text).status == "not_found"
    with pytest.raises(CoreError, match="Invalid profile"):
        catalog.search(profile="X20")


def test_profile_equivalence_preserves_ambiguity_and_arbitrary_series(workbook):
    catalog = import_catalog(workbook([{**BASE, "Код": "TEST-1", "Серия / модель": "CSeries"},
                                     {**BASE, "Код": "TEST-2", "Серия / модель": "СSeries"}]))
    for query in ("C20", "С20"):
        result = catalog.search(query)
        assert result.status == "needs_clarification"
        assert {p.code for p in result.candidates} == {"TEST-1", "TEST-2"}
    assert catalog.search("CSeries").candidates[0].code == "TEST-1"
    assert catalog.search("СSeries").candidates[0].code == "TEST-2"
    assert catalog.search(series="CSeries").candidates[0].code == "TEST-1"
    with pytest.raises(CoreError, match="Conflicting query"):
        catalog.search("C20", profile="C21")


def test_real_catalog_snapshot_and_global_invariants(actual):
    assert sha256(SOURCE.read_bytes()).hexdigest() == EXPECTED_SHA256
    assert len(actual.records) == len({p.code for p in actual.records}) == 592
    assert Counter(p.record_type for p in actual.records) == {
        "product": 585,
        "calculated_bundle": 6,
        "reference": 1,
    }
    sellable = [p for p in actual.records if p.record_type != "reference"]
    assert len(sellable) == 591
    assert all(isinstance(p.price, Decimal) and p.price > 0 and p.unit for p in sellable)
    assert all(p.provenance.source_version and p.provenance.source_row > 0 for p in actual.records)


def test_real_explicit_working_and_full_widths_are_preserved(actual):
    expected = {
        "MT-0003": ("1.1", "1.18"),
        "MT-0010": ("1.15", "1.212"),
        "MT-0014": ("1.15", "1.2"),
        "SD-0016": ("0.226", "0.260"),
        "SD-0029": ("0.234", "0.267"),
    }
    labelled = [p for p in actual.records if p.note and "рабочая ширина" in p.note.casefold()
                and "полная" in p.note.casefold()]
    assert Counter(p.category for p in labelled) == {"Металлочерепица": 16, "Металлосайдинг": 16}
    assert all(p.working_width is not None and p.full_width is not None for p in labelled)
    by_code = {p.code: p for p in actual.records}
    for code, (working, full) in expected.items():
        assert by_code[code].working_width == Decimal(working)
        assert by_code[code].full_width == Decimal(full)


def test_real_exact_lookup_price_unit_availability_and_provenance(actual):
    result = actual.search("pf-0042")
    assert result.status == "found"
    product = result.candidates[0]
    assert product.code == "PF-0042"
    assert (product.price, product.unit, product.availability) == (Decimal("3150"), "м²", "Под заказ")
    assert product.provenance.source_sheet == "Все товары"
    assert product.provenance.source_row == 47
    assert product.provenance.as_of == "unknown"
    assert actual.get_price("PF-0042") == result
    json.dumps(result.to_dict(), ensure_ascii=False)


def test_real_ambiguous_query_and_decimal_normalization(actual):
    dot = actual.search("серый профлист 0.45")
    comma = actual.search("серый профлист 0,45")
    assert dot == comma
    assert dot.status == "needs_clarification"
    assert {"profile", "coating"}.issubset(set(dot.clarify_fields))
    assert len(dot.candidates) == 15
    assert all(p.category == "Профлист" and p.thickness == Decimal("0.45") for p in dot.candidates)


def test_real_exact_profile_thickness_coating_lookup(actual):
    structured = actual.search(category="Профлист", profile="С20", thickness="0,45", coating="матовый")
    text = actual.search("Профлист C20 0.45 Матовый")
    assert structured == text
    assert structured.status == "found"
    assert structured.candidates[0].code == "PF-0042"


def test_real_brand_series_lookups(actual):
    cases = (
        ("Фасадные панели", "Döcke", "Berg", "FP-0017"),
        ("Сайдинг", "Grand Line", "Tundra", "SD-0005"),
    )
    for category, brand, series, expected in cases:
        result = actual.search(category=category, brand=brand, series=series)
        assert result.status == "found"
        assert result.candidates[0].code == expected


def test_real_gutter_system_never_mixes_series(actual):
    result = actual.search(category="Водосток", brand="Döcke", series="LUX D140/100", name="Воронка")
    assert result.status == "needs_clarification"
    assert {p.code for p in result.candidates} == {"VS-0046", "VS-0060"}
    assert all((p.brand, p.series) == ("Döcke", "LUX D140/100") for p in result.candidates)
    assert "color" in result.clarify_fields


def test_real_availability_is_not_promoted_to_stock(actual):
    assert actual.search(code="SD-0005").candidates[0].availability == "Уточнить"
    assert actual.search(code="PF-0042").candidates[0].availability == "Под заказ"
    assert actual.search(availability="В наличии").status == "not_found"


def test_real_reference_and_calculated_bundle_semantics(actual):
    assert actual.get_price("PF-0007").status == "not_found"
    assert all(p.record_type != "reference" for p in actual.search(category="Профлист").candidates)
    bundle = actual.search(code="VE-0020")
    assert bundle.status == "found"
    product = bundle.candidates[0]
    assert product.record_type == "calculated_bundle"
    assert product.warnings
    assert (product.price, product.unit) == (Decimal("92890"), "комплект")


def test_real_catalog_options_are_constrained(actual):
    options = actual.get_catalog_options(category="Водосток", brand="Döcke", series="LUX D140/100")
    assert options.values["brand"] == ("Döcke",)
    assert options.values["series"] == ("LUX D140/100",)
    assert all(p.series == "LUX D140/100" for p in options.result.candidates)
    assert "confidence" not in options.to_dict()


def test_real_text_parser_guardrails(actual):
    assert actual.search("Профлист C20 0.45 Матовый RAL 7024").candidates[0].code == "PF-0042"
    assert actual.search("Профлист C20 0.45 Матовый СинийНеизвестный").status == "not_found"
    assert actual.search("профлисст").status == "not_found"
    assert actual.search("ZZ-999999").status == "not_found"


def test_importer_is_read_only_and_provenance_is_deterministic(workbook):
    path = workbook()
    before = path.read_bytes()
    first = import_catalog(path).records[0]
    second = import_catalog(path).records[0]
    assert path.read_bytes() == before
    assert first.provenance.source_version == f"source.xlsx:{sha256(before).hexdigest()}"
    assert first.provenance.source_version == second.provenance.source_version
    assert first.provenance.source_file == str(path.resolve())
    assert first.provenance.source_sheet == "Все товары"
    assert first.provenance.source_row == 4
    assert first.provenance.imported_at and first.provenance.as_of == "unknown"


def test_importer_handles_repeated_and_reordered_headers(workbook):
    path = workbook([BASE, {**BASE, "Код": "TEST-2"}], repeated=True)
    book = load_workbook(path)
    sheet = book.active
    sheet.append(list(reversed(HEADERS)))
    sheet.append([{**BASE, "Код": "TEST-3"}.get(h) for h in reversed(HEADERS)])
    book.save(path)
    book.close()
    catalog = import_catalog(path)
    assert [p.code for p in catalog.records] == ["TEST-1", "TEST-2", "TEST-3"]
    assert catalog.records[-1].price == Decimal("100.05")


def test_importer_does_not_rely_on_declared_dimensions(workbook):
    path = workbook([BASE, {**BASE, "Код": "TEST-2"}])
    with ZipFile(path) as archive:
        entries = {name: archive.read(name) for name in archive.namelist()}
    xml = entries["xl/worksheets/sheet1.xml"].decode()
    entries["xl/worksheets/sheet1.xml"] = re.sub(r'<dimension[^>]*/>', '<dimension ref="A1:A1"/>', xml).encode()
    with ZipFile(path, "w", ZIP_DEFLATED) as archive:
        for name, data in entries.items():
            archive.writestr(name, data)
    assert [p.code for p in import_catalog(path).records] == ["TEST-1", "TEST-2"]


def test_importer_normalizes_unicode_decimal_and_units(workbook):
    path = workbook([{**BASE, "Код": " ＴＥＳＴ‑１ ", "Толщина, мм": "0,45", "За": " м² ", "Бренд": "  Brand\u00a0Name "}])
    product = import_catalog(path).records[0]
    assert product.code == "TEST-1"
    assert product.thickness == Decimal("0.45")
    assert product.brand == "Brand Name"
    assert product.unit == "м²"


def test_record_type_is_data_driven(workbook):
    catalog = import_catalog(workbook([
        {**BASE, "Код": "ANY-1", "Подкатегория": "Справочная строка", "Цена, тг": None, "Толщина, мм": "любая"},
        {**BASE, "Код": "ANY-2", "За": "комплект", "Примечание": "Расчётная сумма 3 компонентов. Не отдельный артикул поставщика."},
        {**BASE, "Код": "ANY-3", "За": "комплект", "Примечание": "Заводской комплект"},
    ]))
    assert [p.record_type for p in catalog.records] == ["reference", "calculated_bundle", "product"]
    assert catalog.search(code="ANY-1").status == "not_found"
    assert catalog.search(code="ANY-2").candidates[0].warnings


def test_explicit_width_formats_and_conflicts(workbook):
    notes = (
        "Рабочая/полная ширина 1,1/1,15 м.",
        "Рабочая ширина 1,1 м, полная 1,15 м.",
        "Рабочая ширина 1,1 м; полная 1,15 м.",
    )
    for note in notes:
        product = import_catalog(workbook([{**BASE, "Примечание": note}])).records[0]
        assert (product.working_width, product.full_width) == (Decimal("1.1"), Decimal("1.15"))
    with pytest.raises(CoreError) as raised:
        import_catalog(workbook(
            [{**BASE, "Рабочая ширина, м": 1.2, "Примечание": notes[0]}],
            headers=HEADERS + ["Рабочая ширина, м"],
        ))
    assert raised.value.code == "partial_data"
    for note in ("Рабочая ширина 1.1 м, полная 1.18 м. Рабочая ширина 1.2 м.",
                 "Рабочая/полная ширина 1.1/1.18 м. Рабочая/полная ширина 1.1/1.2 м."):
        with pytest.raises(CoreError) as conflict:
            import_catalog(workbook([{**BASE, "Примечание": note}]))
        assert conflict.value.code == "partial_data"


def test_unlabelled_width_is_not_invented(workbook):
    product = import_catalog(workbook([{**BASE, "Ширина, м": 1.15}])).records[0]
    assert product.width == Decimal("1.15")
    assert product.working_width is None
    assert product.full_width is None
    for note in ("Размеры 1.1/1.18 м.", "Ширина 1.1 м, полная 1.18 м."):
        product = import_catalog(workbook([{**BASE, "Примечание": note}])).records[0]
        assert product.working_width is product.full_width is None


def test_v1_source_schema_is_fail_closed(workbook):
    for header in REQUIRED_V1_SCHEMA:
        for headers in ([h for h in HEADERS if h != header],
                        ["Unknown" if h == header else h for h in HEADERS]):
            with pytest.raises(CoreError, match="Invalid worksheet header") as raised:
                import_catalog(workbook(headers=headers))
            assert raised.value.code == "partial_data", header


def test_invalid_product_rows_are_rejected_atomically(workbook):
    cases = (
        ("Цена, тг", "неизвестно"),
        ("Цена, тг", 0),
        ("За", "банка"),
        ("Наличие", "Наверное есть"),
        ("Код", None),
        ("Код", "BAD CODE!"),
        ("Толщина, мм", "0.4?"),
        ("Упаковка, шт.", 1.5),
    )
    for field, value in cases:
        with pytest.raises(CoreError) as raised:
            import_catalog(workbook([BASE, {**BASE, "Код": "TEST-2", field: value}]))
        assert raised.value.code == "partial_data", (field, value)
        assert any(issue.source_row == 5 for issue in raised.value.issues)


def test_formula_cells_in_critical_source_fields_are_rejected(workbook):
    for field in ("Цена, тг", "Примечание"):
        with pytest.raises(CoreError) as raised:
            import_catalog(workbook([{**BASE, field: "=1+1"}]))
        assert raised.value.code == "partial_data", field
        assert any("Formula" in issue.reason for issue in raised.value.issues)


def test_duplicate_code_reports_both_rows(workbook):
    with pytest.raises(CoreError) as raised:
        import_catalog(workbook([BASE, {**BASE, "Цена, тг": 999}]))
    issue = next(i for i in raised.value.issues if i.reason == "Duplicate code")
    assert (issue.source_row, issue.related_row) == (5, 4)


def test_partial_product_row_never_publishes_partial_catalog(workbook):
    with pytest.raises(CoreError) as raised:
        import_catalog(workbook([BASE, {"Код": "TEST-2", "Товар": "Не заполнен"}]))
    assert raised.value.code == "partial_data"
    assert any(issue.source_row == 5 for issue in raised.value.issues)


def test_source_failures_are_not_not_found(workbook, tmp_path):
    missing = tmp_path / "absent.xlsx"
    broken = tmp_path / "broken.xlsx"
    broken.write_bytes(b"not xlsx")
    cases = (missing, broken, workbook(sheet_name="Other"))
    for source in cases:
        with pytest.raises(CoreError) as raised:
            import_catalog(source)
        assert raised.value.code == "source_unavailable"
        assert raised.value.to_dict()["error"] != "not_found"


def test_empty_sheet_and_broken_repeated_header_fail_closed(workbook):
    with pytest.raises(CoreError) as empty:
        import_catalog(workbook([]))
    assert empty.value.code == "partial_data"

    path = workbook()
    book = load_workbook(path)
    book.active.append([h if h != "За" else "Неизвестная единица" for h in HEADERS])
    book.save(path)
    book.close()
    with pytest.raises(CoreError) as broken:
        import_catalog(path)
    assert broken.value.code == "partial_data"


def test_explicit_as_of_is_validated(workbook):
    headers = HEADERS + ["Дата актуальности"]
    catalog = import_catalog(workbook([{**BASE, "Дата актуальности": date(2026, 10, 1)}], headers=headers))
    assert catalog.records[0].provenance.as_of.startswith("2026-10-01")
    with pytest.raises(CoreError) as raised:
        import_catalog(workbook([{**BASE, "Дата актуальности": "сегодня"}], headers=headers))
    assert raised.value.code == "partial_data"


def test_invalid_queries_and_conflicts_are_rejected(actual):
    bad_calls = (
        lambda: actual.search(),
        lambda: actual.search(unknown=1),
        lambda: actual.search(thickness="abc"),
        lambda: actual.search("Профлист 0.45 0.5"),
        lambda: actual.search("Профлист 0.45", category="Водосток"),
    )
    for call in bad_calls:
        with pytest.raises(CoreError) as raised:
            call()
        assert raised.value.code == "invalid_query"


def test_decimal_money_round_trips_exactly(workbook):
    catalog = import_catalog(workbook([{**BASE, "Цена, тг": "1234,05"}]))
    product = catalog.get_price("TEST-1").candidates[0]
    assert product.price == Decimal("1234.05")
    assert product.to_dict()["price"] == "1234.05"


def test_real_all_77_paired_profsheet_widths(actual):
    pairs = [(p, re.search(r"Рабочая/полная ширина ([\d.,]+)/([\d.,]+) м", p.note or ""))
             for p in actual.records if p.category == "Профлист"]
    pairs = [(p, match) for p, match in pairs if match]
    assert len(pairs) == 77
    for p, match in pairs:
        expected = tuple(Decimal(v.replace(",", ".")) for v in match.groups())
        assert (p.working_width, p.full_width) == expected


def test_bundle_note_schema_cannot_silently_change_record_type(workbook):
    record = {**BASE, "За": "комплект",
              "Примечание": "Расчётная сумма компонентов. Не отдельный артикул поставщика."}
    for headers in ([h for h in HEADERS if h != "Примечание"],
                    ["Комментарий" if h == "Примечание" else h for h in HEADERS]):
        with pytest.raises(CoreError) as raised:
            import_catalog(workbook([record], headers=headers))
        assert raised.value.code == "partial_data"
        assert "note" in raised.value.issues[0].reason
