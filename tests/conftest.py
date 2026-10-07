from pathlib import Path
import pytest
from openpyxl import Workbook
from ai_bazis.product_core import import_catalog

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "data" / "BAZIS_catalog_manager_polished_v8_source_audited.xlsx"
HEADERS = ["Класс", "Код", "Товар", "Подкатегория", "Бренд", "Серия / модель", "Материал",
           "Толщина, мм", "Длина, м", "Ширина, м", "Площадь, м²/шт", "Цвета / варианты",
           "Вид / покрытие", "Цена, тг", "За", "Наличие", "Срок поставки", "Упаковка, шт.", "Примечание"]
BASE = {"Класс": "Профлист", "Код": "TEST-1", "Товар": "Профнастил C20", "Бренд": "Бренд",
        "Серия / модель": "C20", "Толщина, мм": 0.45, "Цена, тг": 100.05, "За": "м²",
        "Наличие": "Уточнить", "Цвета / варианты": "Серый / Коричневый", "Вид / покрытие": "Матовый"}


@pytest.fixture(scope="session")
def actual():
    return import_catalog(SOURCE)


@pytest.fixture
def workbook(tmp_path):
    def make(records=None, headers=None, preamble=True, repeated=False, sheet_name="Все товары"):
        path = tmp_path / "source.xlsx"
        book = Workbook()
        sheet = book.active
        sheet.title = sheet_name
        if preamble:
            sheet.append(["Название"])
            sheet.append([])
        headings = headers or HEADERS
        sheet.append(headings)
        for index, record in enumerate(records if records is not None else [BASE]):
            if repeated and index:
                sheet.append(["Профлист"])
                sheet.append([])
                sheet.append(headings)
            sheet.append([record.get(h) for h in headings])
        book.save(path)
        book.close()
        return path
    return make
